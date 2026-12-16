"""Prove a single visible sequence against every original phase record."""

from dataclasses import dataclass, replace
import math

from ...domain import FiniteInterval
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_ordinal_role_evidence import ordinal_role_check_work
from .template_model import SeparatorRelation, SequenceBindingUse
from .template_source_domain import source_clipped_terminal_roles
from .template_terminal_sequence import _anchor_sequence


def _same_sequence(fit, domain, faces):
    if (not faces.clips_last_photo(fit.template)
            or source_clipped_terminal_roles(fit, domain) != (2 * fit.template.count - 1,)
            or fit.role_bindings[-1] is not None
            or any(not isinstance(r, SeparatorRelation) for r in fit.adjacency_relations)):
        return False
    seen = set()
    for binding, key, span in zip(fit.role_bindings[::2], faces.photo_start_ids, faces.start_intervals, strict=True):
        if (binding is None or binding.observation_id != key or binding.use != SequenceBindingUse.PHASE_ANCHOR
                or binding.line_evidence is None or binding.line_evidence.sequence_connection_constraint is not None
                or binding.line_evidence.physical_position_offset_px != FiniteInterval.exact(0.)
                or binding.full_position_interval_px.minimum < span.minimum
                or binding.full_position_interval_px.maximum > span.maximum):
            return False
        groups = {binding.evidence_group_id, binding.binding_support_id, *binding.correlated_binding_group_ids}
        if not seen.isdisjoint(groups):
            return False
        seen.update(groups)
    return True


def _crosses_leader(fits, faces):
    # A model-only start must lie inside the opaque leader in *every*
    # version, including the entire tilt and position envelope. Also
    # require the raw scanner exit, never a bound photographic end.
    first, past = faces.opaque_interval
    for fit in fits:
        end = fit.role_bindings[-1]
        if (not faces.clips_last_photo(fit.template) or any(fit.role_bindings[:-1])
                or end is None or end.observation_id != faces.scanner_end_id
                or end.line_evidence is None or end.line_evidence.sequence_connection_constraint is not None
                or end.line_evidence.physical_position_offset_px != FiniteInterval.exact(0.)):
            return False
        direction = end.line_evidence.fit_direction_interval_degrees
        angle = max(SPEC.maximum_measurable_line_angle_degrees, abs(direction.minimum), abs(direction.maximum))
        if angle >= 90.:
            return False
        guard = faces.source_shape[1] * math.tan(math.radians(angle)) + faces.guard
        start = fit.model_full_role_intervals_px[0]
        if start.minimum - guard <= first - .5 or start.maximum + guard >= past - .5:
            return False
    return True


def scan_end_members(members, domain, by_id, *, projected, constrained=False):
    """Keep all equivalent producers or none. Never rank a residual subset of holder-only fits."""
    roles = domain.native_ordinal_roles
    faces = roles.scan_end_faces
    if (domain.terminal_padding or domain.terminal_stock_protections or domain.interior_start_boundaries
            or domain.complete_aperture_roles or not members or faces is None):
        return ()
    traces = len(roles.compartments[0].original_trace_bounds)
    limit = ordinal_role_check_work(2 * len(roles.compartments), traces)
    survivors = []
    common = None
    for m in members:
        if not m.input_residual_compatible or m.source_domain_admitted is False:
            continue
        variants = (m.input_fit,) if m.projected_fit is None else (m.input_fit, m.projected_fit)
        conflicts, _ = roles.role_conflicts(variants, by_id, transition_guard_px=faces.guard, work_limit=limit)
        if conflicts or _crosses_leader(variants, faces):
            continue
        if (m.holder_admitted or not m.phase_anchor_ceiling_satisfied
                or not all(_same_sequence(fit, domain, faces) for fit in variants)):
            return ()
        if projected:
            if _anchor_sequence(m, domain, constrained_scan=constrained) is None:
                return ()
            if common is None:
                common = m.projected_fit
            elif m.projected_fit != common:
                return ()
        survivors.append(m.record_ordinal)
    return tuple(survivors)


@dataclass(frozen=True, slots=True)
class ScanEndSelection:
    current_scope_id: str
    records: tuple[tuple[str, tuple[int, ...]], ...]

    def __post_init__(self):
        if (self.current_scope_id not in dict(self.records) or len(dict(self.records)) != len(self.records)
                or any(not keys or keys != tuple(sorted(set(keys))) or min(keys) < 0 for _, keys in self.records)):
            raise ValueError('scan-end admission lost its complete original records')


def scan_end_selection(scopes, scope_id, fit, domain, edges):
    roles = None if domain is None else domain.native_ordinal_roles
    if roles is None or roles.scan_end_faces is None or not _same_sequence(fit, domain, roles.scan_end_faces):
        return None
    by_id = {edge.observation_id: edge for edge in edges}
    ids = tuple(b.observation_id if b else None for b in fit.role_bindings)
    records = []
    has_direct = False
    for scope in scopes:
        if (scope.bound_exceeded or scope.template != fit.template or scope.source_domain is None
                or scope.source_domain not in (domain, replace(domain, native_ordinal_roles=None))):
            return None
        if scope.scope_id == scope_id and (scope.source_domain != domain or not scope.projection_evaluated):
            return None
        keys = scan_end_members(scope.members, domain, by_id, projected=scope.projection_evaluated,
                                constrained=bool(scope.adjacency_relations))
        if not keys:
            return None
        for key in keys:
            m = scope.members[key]
            if scope.projection_evaluated and not scope.adjacency_relations:
                has_direct = True
            if any(tuple(b.observation_id if b else None for b in state.role_bindings) != ids
                   for state in (m.input_fit, m.projected_fit) if state is not None):
                return None
        records.append((scope.scope_id, keys))
    return ScanEndSelection(scope_id, tuple(records)) if has_direct and scope_id in dict(records) else None


def scan_end_cost(scopes, phase_input):
    domain = phase_input.source_domain
    roles = None if domain is None else domain.native_ordinal_roles
    if roles is None or roles.scan_end_faces is None:
        return 0, 0
    edges = phase_input.observations
    n = len(roles.compartments)
    traces = len(roles.compartments[0].original_trace_bounds)
    records = sum(len(s.members) for s in scopes)
    visits = (4096 + 128*n + 32*len(edges) + 64*len(roles.original_witnesses)
              + records*(ordinal_role_check_work(2*n, traces) + 256*n))
    return visits, 8192 + 256*(len(edges)+records+n)


def covers_scan_end(selection, admission, fit, outputs):
    """Retain every source obligation. Only the latent camera edge may be off the scan."""
    domain = admission.source_domain
    roles = None if domain is None else domain.native_ordinal_roles
    if (not isinstance(selection, ScanEndSelection) or roles is None or roles.scan_end_faces is None
            or not _same_sequence(fit, domain, roles.scan_end_faces)
            or not admission.original_source_domain_admitted or not admission.current_source_domain_admitted
            or admission.original_model_role_positions_px != admission.current_model_role_positions_px
            or admission.original_geometry_fingerprint != admission.current_geometry_fingerprint
            or admission.original_holder_admitted or admission.current_holder_admitted
            or len(outputs) != len(roles.compartments)):
        return False
    long = int(domain.width_axis == BoundaryAxis.Y)
    length, across = roles.scan_end_faces.source_shape
    extent = domain.source_extent
    if (admission.holder_span_px != FiniteInterval(0., length - 1.)
            or (length, across) != ((extent.height, extent.width) if long else (extent.width, extent.height))):
        return False
    for part, output in zip(roles.compartments, outputs, strict=True):
        if output.source_extent != extent or output.sampling_authority_box != domain.sampling_authority_box:
            return False
        points = output.mandatory_source_footprint
        x0, x1 = min(p[1-long] for p in points), max(p[1-long] for p in points)
        y0, y1 = min(p[long] for p in points), max(p[long] for p in points)
        if {(p[1-long], p[long]) for p in points} != {(x, y) for x in (x0, x1) for y in (y0, y1)}:
            return False
        if any(not (x0 <= box.left-.5 and box.right-.5 <= x1 and y0 <= box.top-.5 and box.bottom-.5 <= y1)
               for box, _ in (roles.original_witnesses[i] for i in part.witness_indices)):
            return False
    return y1 >= length - .5 and max(p[long] for p in output.requested_source_footprint) >= length - .5
