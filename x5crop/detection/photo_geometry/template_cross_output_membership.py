"""One complete enclosing-output set predicate for global and scoped Cross.

The caller must separately prove complete original registration/membership,
parent scope, physical projection and output budgets. This preserves every
retained AP diagnostic; it neither refutes nor promotes an unqualified group.
"""

from .template_cross_model import CrossFitCompetition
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


def complete_scoped_enclosing_output_members(cross: CrossFitCompetition):
    """The Frame extension admits no nonempty formal AP production group."""
    if not isinstance(cross, CrossFitCompetition):
        raise TypeError('scoped enclosing membership requires its original Cross competition')
    if cross.fit_groups or cross.conditional_fit_groups:
        return None
    return complete_enclosing_output_members(cross)
