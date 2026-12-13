"""Exclude an unchanged direct role on the far side of a measured stock wall."""

from ...domain import FiniteInterval
from .model import SPATIAL_SUPPORT_REGION_COUNT
from .native_material_compartments import NativeCompartmentRoleRefutation
from .observation_types import BoundaryEdgeMeasurementBasis
from .template_photo_support import native_sequence_projection


def _unchanged_direct_line(binding, edge):
    if binding is None or binding.observation_id != edge.observation_id:
        return False
    line = binding.line_evidence
    return (line is not None and line.observation_id == edge.observation_id
        and line.sequence_connection_constraint is None
        and line.reference_trace_px == edge.reference_trace_px
        and line.physical_position_offset_px == FiniteInterval.exact(0.)
        and line.physical_line_region == edge.physical_line_region
        and line.fit_direction_interval_degrees == edge.fit_direction_interval_degrees
        and binding.full_position_interval_px == edge.full_position_interval_px)


def _opposite_face_conflict(guarded, plan, face, variants, edge, guard):
    parts = guarded.partition.compartments
    count = len(parts)
    direction = guarded.direction
    ordinal = plan.divider_ordinal
    if (not 1 <= ordinal < count or guard <= 0 or not variants
            or any((fit.template.direction, fit.template.count) != (direction, count) for fit in variants)):
        return None
    own = plan.role_index(count, direction)
    index = own + (1 if own % 2 else -1)
    identity = plan.original_edge_id
    dark = plan.increasing_side_dark
    divider = guarded.divider_reads[ordinal - 1].plan
    side, opposite = ((divider.left_ids, divider.right_ids) if dark else (divider.right_ids, divider.left_ids))
    if (opposite or identity not in side or plan.broad_edge_id not in side or identity == plan.broad_edge_id
            or (face.original_edge_id, face.material_edge_id, face.increasing_side_dark)
                != (identity, plan.broad_edge_id, dark)
            or edge.observation_id != identity or edge.polarity != (-1 if dark else 1)
            or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
            or edge.physical_line_region is None or edge.full_direction_interval_degrees is None
            or edge.sequence_connection_constraint is not None or edge.native_broad_supports
            or any(not _unchanged_direct_line(fit.role_bindings[index], edge) for fit in variants)):
        return None
    # A direct line must be observed on every original trace.  Missing
    # measurements cannot be filled from the auxiliary face or from a fit.
    bounds = parts[ordinal if dark else ordinal - 1].original_trace_bounds
    traces = tuple(t for t, _ in bounds)
    if (len(traces) < SPATIAL_SUPPORT_REGION_COUNT or tuple(sorted(set(traces))) != traces
            or tuple(sample.trace for sample in face.samples) != traces
            or tuple(edge.trace_coordinates_px) != traces or len(edge.transition_ids) != len(traces)
            or len(set(edge.transition_ids)) != len(traces)):
        return None
    original = guarded.ordinal_roles.positions_by_transition
    position = edge.full_position_interval_px
    protection = edge.position_protection_interval_px
    if protection is not None:
        position = FiniteInterval(min(position.minimum, protection.minimum), max(position.maximum, protection.maximum))
    first = pair = None
    for (trace, possible), key, sample in zip(bounds, edge.transition_ids, face.samples, strict=True):
        point = original.get(key)
        if (point is None or point[0] != trace or key not in sample.source_transition_ids
                or not sample.minimum_signed_material_contrast_codes >= 1.):
            return None
        # The full marginal angle and the entire joint region are both
        # observed on this exact trace. Unmeasured directions, offsets or
        # incomplete fits retain the general compartment check.
        domain = FiniteInterval(trace - .5, trace + .5)
        projected = native_sequence_projection(position, edge.full_direction_interval_degrees,
            edge.reference_trace_px, edge.physical_line_region, domain)
        sites = (projected, point[1], sample.observed_center_px,
                 face.shared_native_region.project(domain.minimum), face.shared_native_region.project(domain.maximum))
        native = FiniteInterval(min(v.minimum for v in sites), max(v.maximum for v in sites))
        expanded = FiniteInterval(possible.minimum - guard, possible.maximum + guard)
        separated = native.maximum < expanded.minimum if dark else native.minimum > expanded.maximum
        if separated:
            if first is not None and pair is None:
                pair = first
            first = (trace, native, expanded)
        else:
            first = None
    if pair is not None:
        return NativeCompartmentRoleRefutation(index, identity, *pair, opposite_face_id=plan.broad_edge_id)
    return None


def refute_guarded_opposite_face(guarded, variants, edges, *, transition_guard_px, work_limit):
    """Require a unique signed side plus adjacent, fully disjoint native traces."""
    read = guarded.face_read
    if read is None or not read.plans:
        return None, 0
    parts = guarded.partition.compartments
    n = len(parts[0].original_trace_bounds)
    spent = 4 * len(parts)
    if spent > work_limit:
        return None, 0
    if all(d.plan.left_ids and d.plan.right_ids for d in guarded.divider_reads):
        return None, spent
    planning = 128 * (len(read.plans) + len(parts) + 1)
    if spent + planning > work_limit:
        return None, spent
    spent += planning
    roles = read.roles(len(parts), guarded.direction)
    for plan, face in read.connected_faces:
        edge = edges.get(plan.original_edge_id)
        role = plan.role_index(len(parts), guarded.direction)
        index = role + (1 if role % 2 else -1)
        if (edge is None or (role, plan.original_edge_id) not in roles or not variants
                or not 0 <= index < len(variants[0].role_bindings)
                or (binding := variants[0].role_bindings[index]) is None
                or binding.observation_id != plan.original_edge_id):
            continue
        if (edge.physical_line_region is None or not 1 <= plan.divider_ordinal < len(parts)
                or len(face.samples) != n or len(edge.transition_ids) != n):
            continue
        vertices = len(edge.physical_line_region.vertices) + len(face.shared_native_region.vertices)
        wall = guarded.divider_reads[plan.divider_ordinal - 1].plan
        cost = 128 * (n + len(variants) + 1) * (1 + vertices) + 4 * (len(wall.left_ids) + len(wall.right_ids))
        if spent + cost > work_limit:
            break
        spent += cost
        conflict = _opposite_face_conflict(guarded, plan, face, variants, edge, transition_guard_px)
        if conflict is not None:
            return conflict, spent
    return None, spent
