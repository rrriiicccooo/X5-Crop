"""Verify visible end coverage without promoting the extrapolated camera edge."""

from dataclasses import dataclass

from ...domain import Box, EvidenceState, FiniteInterval
from .model import BoundaryAxis
from .native_short_end import ShortEndDomain
from .output_model import OutputBoundaryUse
from .template_cross_model import CrossFitStatus
from .template_family_membership import MembershipState
from .template_model import SequenceBindingUse


def _inside(span, outer):
    return outer.minimum <= span.minimum <= span.maximum <= outer.maximum


def _terminal_fit(domain, fit):
    index = domain.missing_role
    if (fit.template.direction != domain.direction or fit.template.count != domain.count
            or domain.longitudinal.width >= fit.template.frame_width_px.minimum
            or fit.role_bindings[index] is not None):
        return False
    opposite = fit.role_bindings[index ^ 1]
    end = fit.model_full_role_intervals_px[index]
    return (opposite is not None and opposite.observation_id == domain.opposite_edge
            and opposite.use == SequenceBindingUse.PHASE_ANCHOR
            and _inside(opposite.full_position_interval_px, domain.longitudinal)
            and (end.minimum > domain.shape[0]-.5 if domain.high else end.maximum < -.5))


def _domain_agrees(domain, admission):
    source = admission.source_domain
    if (source is None or source.lane_id != domain.lane_id
            or source.width_axis != domain.axis or source.terminal_padding
            or admission.holder_span_px != FiniteInterval(0., domain.shape[0]-1.)
            or admission.original_holder_admitted or admission.current_holder_admitted
            or not admission.original_source_domain_admitted or not admission.current_source_domain_admitted):
        return False
    roles = source.native_ordinal_roles
    edge = domain.missing_role
    size = source.source_extent
    shape = (size.width, size.height) if domain.axis == BoundaryAxis.X else (size.height, size.width)
    if (shape != domain.shape or source.sampling_authority_box != Box(0, 0, size.width, size.height)
            or roles is not None and (roles.direction != domain.direction or roles.terminal_strip_spans != domain.walls
                or tuple(p.source_normal_extent_px for p in roles.compartments) != domain.compartments)):
        return False
    for violations, terminals in (
            (admission.original_holder_violations, admission.original_source_terminal_role_indices),
            (admission.current_holder_violations, admission.current_source_terminal_role_indices)):
        if (terminals != (edge,) or len(violations) != 1 or violations[0].role_index != edge
                or not violations[0].source_terminal_clipped or violations[0].observation_id is not None):
            return False
    return True


def _bound(binding, height):
    line = binding.line_evidence
    if (line is None or line.physical_line_region is None or line.sequence_connection_constraint is not None
            or binding.observation_id != line.observation_id):
        return None
    offset = line.physical_position_offset_px
    ends = [line.physical_line_region.project(t) for t in (-.5, height-.5)]
    return FiniteInterval(min(binding.full_position_interval_px.minimum, min(x.minimum for x in ends)+offset.minimum),
                          max(binding.full_position_interval_px.maximum, max(x.maximum for x in ends)+offset.maximum))


def history_cost(history):
    fits = [f for f in history if f is not None]
    total = sum(len(b.line_evidence.physical_line_region.vertices) for f in fits for b in f.role_bindings
                if b and b.line_evidence and b.line_evidence.physical_line_region)
    return 4096 + 256*sum(len(f.role_bindings) for f in fits) + 64*total


@dataclass(frozen=True, slots=True)
class ShortEndProtection:
    domain: ShortEndDomain
    # Physical scan order. Include each original native line, even when the
    # corresponding role was later removed in an authorized projection.
    spans: tuple[FiniteInterval, ...]

    def __post_init__(self):
        if (len(self.spans) != self.domain.count or self.spans[-1 if self.domain.high else 0] != self.domain.longitudinal
                or any(a.center >= b.center for a, b in zip(self.spans, self.spans[1:]))):
            raise ValueError("short exposure lost its ordered source protection")

    @classmethod
    def build(cls, domain, admission, history):
        if not _domain_agrees(domain, admission):
            return None
        # Interior slots keep the entire compartment. The far end uses its
        # actual bound outer edge, never an inferred pitch or a new cut.
        ranges = list(domain.compartments)
        far = 0 if domain.high else domain.count-1
        outer = (2*domain.count-1) - domain.missing_role
        far_edge = history[-1].role_bindings[outer]
        if far_edge is None:
            return None
        far_limit = _bound(far_edge, domain.shape[1])
        if far_limit is None or not _inside(far_limit, ranges[far]):
            return None
        ranges[far] = (FiniteInterval(far_limit.minimum, ranges[far].maximum) if domain.high else
                       FiniteInterval(ranges[far].minimum, far_limit.maximum))
        for fit in history:
            if fit is None:
                continue
            if not _terminal_fit(domain, fit):
                return None
            last = fit.role_bindings[outer]
            if last is None or last.observation_id != far_edge.observation_id:
                return None
            for i, binding in enumerate(fit.role_bindings):
                if binding is None:
                    continue
                span = _bound(binding, domain.shape[1])
                if span is None:
                    return None
                k = i//2 if domain.direction > 0 else domain.count-1-i//2
                prior = ranges[k]
                ranges[k] = FiniteInterval(min(prior.minimum, span.minimum), max(prior.maximum, span.maximum))
        if ranges[-1 if domain.high else 0] != domain.longitudinal:
            return None
        return cls(domain, tuple(ranges))

    def covers(self, outputs):
        d = self.domain
        if len(outputs) != d.count:
            return False
        axis = int(d.axis == BoundaryAxis.Y)
        for i, (output, span) in enumerate(zip(outputs[::d.direction], self.spans, strict=True)):
            polygon = output.required_source_footprint
            x, y = zip(*((pt[axis], pt[1-axis]) for pt in polygon), strict=True)
            if (output.lane_id != d.lane_id or output.width_axis != d.axis or output.sequence_direction != d.direction
                    or set(zip(x, y, strict=True)) != {(a, b) for a in (min(x), max(x)) for b in (min(y), max(y))}
                    or not min(x) <= span.minimum < span.maximum <= max(x)):
                return False
            if i == (d.count-1 if d.high else 0) and not min(y) <= d.transverse.minimum < d.transverse.maximum <= max(y):
                return False
            if i in (1, d.count-2):
                a, b = d.width_positions[:2] if i == 1 else d.width_positions[2:]
                if min(x) > a.minimum or max(x) < b.maximum:
                    return False
        return True

    def supports(self, admission, phase, width, context):
        d = self.domain
        direct = phase.direct_role_binding_authority
        if (width is None or width.state != EvidenceState.SUPPORTED or not width.matches_placement(phase.best)
                or context is None or context.terminal_protection is not None or not _domain_agrees(d, admission)
                or not _terminal_fit(d, phase.best) or direct is None or direct.state != EvidenceState.SUPPORTED
                or direct.aperture_domain_required_role_indices or context.competition.status != CrossFitStatus.RESOLVED
                or not context.competition.best.direct_pair or context.competition.best.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                or context.competition.aperture_aspect_ratio_authority.blocks_cross_resolution
                or context.membership_state != MembershipState.COMPLETE or not context.membership_projection_complete
                or not context.local_refinements_closed or any(s != MembershipState.COMPLETE for s in context.membership_scope_states)):
            return False
        anchors = {fact.role_index for fact in direct.facts if fact.has_unconditional_coordinate_authority}
        return ({d.missing_role ^ 1, 2*d.count-1-d.missing_role} <= anchors and
                all(pair.width_px.contains(context.output_source_geometry.fixed_output_size.frame_width_px)
                    for pair in d.width.pairs))
