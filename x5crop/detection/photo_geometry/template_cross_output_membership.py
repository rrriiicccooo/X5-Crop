"""One complete enclosing-output set predicate for global and scoped Cross.

The caller must separately prove complete original registration/membership,
parent scope, physical projection and output budgets. This preserves every
retained AP diagnostic; it neither refutes nor promotes an unqualified group.
"""

from .model import SPATIAL_SUPPORT_REGION_COUNT
from .output_model import OutputBoundaryUse
from .template_cross_model import CrossEvidence, CrossFitCompetition, CrossFitStatus
from .template_measurement_plan_model import MAX_CROSS_PAIRS


def complete_enclosing_output_members(cross: CrossFitCompetition):
    """Return the existing complete support set under the global Common rule."""
    if not isinstance(cross, CrossFitCompetition):
        raise TypeError('complete enclosing membership requires its original Cross competition')
    if (cross.support_output_eligible and 1 < len(cross.enclosing_support_fits) <= MAX_CROSS_PAIRS
            and all(group in cross.fit_groups and not group.fit.conditional_family_ids
                    for group in cross.conditional_fit_groups)
            and not any(group.independently_supported and group.fit.direct_pair
                        for group in cross.fit_groups)
            and tuple(fit.direct_bindings for fit in cross.enclosing_support_fits) == cross.support_pair_bindings
            and all(not fit.conditional_family_ids for fit in cross.enclosing_support_fits)):
        return cross.enclosing_support_fits
    return None


def guarded_enclosing_partition(cross: CrossFitCompetition):
    """Keep conditional explanations as vetoes, never as positive support."""
    ordinary = complete_enclosing_output_members(cross)
    if ordinary:
        return ordinary, ()
    fits = cross.enclosing_support_fits
    if (not cross.support_output_eligible or cross.fit_groups or cross.conditional_fit_groups
            or not 1 < len(fits) <= MAX_CROSS_PAIRS
            or tuple(fit.direct_bindings for fit in fits) != cross.support_pair_bindings):
        return (), ()
    authorized = tuple(fit for fit in fits if not fit.conditional_family_ids)
    if len(authorized) < 2:
        return (), ()
    return authorized, tuple((i, fit) for i, fit in enumerate(fits) if fit.conditional_family_ids)


def scoped_enclosing_veto_indices(fits):
    """Only the complete single-photo support ledger can use these vetoes."""
    if (not 3 <= len(fits) <= MAX_CROSS_PAIRS
            or any(fit.boundary_use != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR for fit in fits)):
        return ()
    scope = fits[0].measurement_scope_id
    if scope is None:
        return ()
    indices = tuple(index for index, fit in enumerate(fits) if fit.conditional_family_ids)
    if not indices:
        return ()
    if (len(fits) - len(indices) < 2
            or len({fit.bound_observation_ids for fit in fits}) != len(fits)
            or any(fit.measurement_scope_id != scope or len(fit.direct_bindings) != 2
                   or any(binding.measurement_scope_id != scope or binding.evidence != CrossEvidence.DIRECT
                          or not binding.role_authorized or not binding.source_spanning_continuous
                          or binding.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
                          or binding.physical_line_region is None or not binding.trace_position_intervals_px
                          for binding in fit.direct_bindings) for fit in fits)):
        return ()
    return indices


def complete_scoped_enclosing_output_members(cross: CrossFitCompetition, *, refuted_edges=(), measured_edges=()):
    """The Frame extension admits no nonempty formal AP production group."""
    if not isinstance(cross, CrossFitCompetition):
        raise TypeError('scoped enclosing membership requires its original Cross competition')
    if cross.fit_groups or cross.conditional_fit_groups:
        return None
    if not measured_edges:
        if (not refuted_edges and cross.status == CrossFitStatus.UNRESOLVED
                and cross.support_output_eligible
                and tuple(fit.direct_bindings for fit in cross.enclosing_support_fits) == cross.support_pair_bindings
                and scoped_enclosing_veto_indices(cross.enclosing_support_fits)):
            # Retain the producer order. Conditional pairs must be covered
            # by the independently positioned window, never help place it.
            return cross.enclosing_support_fits
        return complete_enclosing_output_members(cross)
    original = cross.enclosing_support_fits
    if (not refuted_edges or len(measured_edges) != 2
            or not cross.support_output_eligible or not 1 < len(original) <= MAX_CROSS_PAIRS
            or tuple(fit.direct_bindings for fit in original) != cross.support_pair_bindings):
        return None
    remaining = tuple(fit for fit in original if not any(
        (binding.role, binding.observation_id) in refuted_edges for binding in fit.direct_bindings))
    if len(remaining) != 1:
        return None
    fit, = remaining
    if (fit.conditional_family_ids or fit.measurement_scope_id is None
            or fit.bound_observation_ids != measured_edges
            or any(binding.measurement_scope_id != fit.measurement_scope_id for binding in fit.direct_bindings)):
        return None
    return remaining
