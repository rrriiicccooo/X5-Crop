"""Reconcile only the long-axis position of an already unselected Review.

The original placements and all competing hypotheses keep their own identities.
No result of this check is input to selection or to a physical measurement.
"""

from dataclasses import dataclass, replace

from ...domain import Box, EvidenceState
from ...geometry.convex import convex_hull
from .model import BoundaryAxis
from .output_model import DirectUseBudgetAssessment, OutputBoundaryUse, OutputFootprint
from .template_placement import FormatPlacement


@dataclass(frozen=True)
class LongWindowReview:
    runner: FormatPlacement
    originals: tuple[OutputFootprint, ...]
    runner_budgets: tuple[DirectUseBudgetAssessment, ...]

    @property
    def balanced(self):
        return not self.runner_budgets


def review_window_cost(parent, outputs, other):
    n = len(outputs)
    v = sum(len(item.mandatory_source_footprint) for item in (*outputs, *other))
    # Each pair contributes at most its two original hulls. No extra
    # long-axis projection, LP or raw measurement is scheduled.
    support = parent.cross_fit.enclosing_support_pair
    t = 0
    if support is not None:
        for binding, traces in zip(parent.cross_fit.direct_bindings,
                (support.top_trace_coordinates_px, support.bottom_trace_coordinates_px), strict=True):
            constraint = (binding.coarse_native_constraint or parent.support_connection_for(binding.observation_id)
                          or binding.native_continuity_constraint)
            t += (4 + 2 * len(traces) if constraint is None else
                  4 + len(constraint.physical_line_region.vertices))
    units = 8192 + 32768 * n + 128 * v * (1 + v.bit_length()) + 32 * t * t
    retained = 4096 + 16384 * n + 128 * v
    return units, retained + 131072 + 1024 * (v + t), retained


def _range(points, index):
    return min(p[index] for p in points), max(p[index] for p in points)


def _contains(outer, inner):
    return outer[0] <= inner[0] and outer[1] >= inner[1]


def _original(placement, output, ordinal):
    extent = output.source_extent
    return (output.lane_ordinal == ordinal and output.lane_id == placement.lane_id
            and output.envelope.placement_id == placement.placement_id
            and output.fixed_size == placement.source_scan_geometry.fixed_output_size
            and output.width_axis == placement.width_axis
            and output.sequence_direction == placement.sequence_fit.template.direction
            and not output.balanced_review_width and not output.saturation_facts
            and output.sampling_authority_box == Box(0, 0, extent.width, extent.height)
            and output.compartment_window is None and output.raster_axis_long_start_px is None
            and output.native_compartment_protection is None
            and all(-.5 <= x <= extent.width - .5 and -.5 <= y <= extent.height - .5
                    for x, y in output.mandatory_source_footprint))


def reconcile_long_windows(parent, originals, runner, other):
    """Intersect containment intervals, keeping Cross fixed for the whole source."""
    from .template_feasible_geometry import _support_cross_vertices
    from .template_output import (
        _rebuild_protected_window, common_member_budget_assessment, template_direct_use_budget_assessment,
    )

    n = parent.output_slot_count
    if (n < 2 or len(originals) != n or len(other) not in (0, n)
            or runner.placement_id == parent.placement_id or runner.output_slot_count != n
            or parent.lane_id != runner.lane_id or parent.cross_fit != runner.cross_fit
            or parent.source_scan_geometry != runner.source_scan_geometry
            or parent.width_axis != runner.width_axis
            or parent.sequence_fit.template.direction != runner.sequence_fit.template.direction):
        return None
    k = int(parent.width_axis == BoundaryAxis.Y)
    mandatory = []
    for i, original in enumerate(originals):
        if (not _original(parent, original, i + 1)
                or template_direct_use_budget_assessment(parent, original).state != EvidenceState.SUPPORTED):
            return None
        protected = original.mandatory_source_footprint
        if other:
            alternate = other[i]
            if (not _original(runner, alternate, i + 1)
                    or original.geometry_id == alternate.geometry_id
                    or original.source_extent != alternate.source_extent
                    or original.authority_profile_id != alternate.authority_profile_id
                    or template_direct_use_budget_assessment(runner, alternate).state != EvidenceState.SUPPORTED
                    or not _contains(_range(original.requested_source_footprint, 1-k),
                                     _range(alternate.mandatory_source_footprint, 1-k))):
                return None
            protected = convex_hull((*protected, *alternate.mandatory_source_footprint))
        low, high = _range(protected, k)
        if high - low > original.fixed_size.maximum_width_px:
            return None
        mandatory.append(protected)

    # Projecting the original canonical center onto nested intervals gives
    # the closest legal point to the current center. A runner with no usable
    # geometry contributes no constraints: balance the primary's own room.
    support = (_support_cross_vertices(parent)[0]
               if parent.cross_fit.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR else ())
    outputs, budgets, paired = [], [], []
    changed = False
    for i, (original, protected) in enumerate(zip(originals, mandatory, strict=True)):
        output = _rebuild_protected_window(parent, None, parent.frames[i], original, protected,
            balance_width=not other, review_support_vertices=support)
        window = output.requested_source_footprint
        old = original.requested_source_footprint
        if output.saturation_facts or _range(old, 1-k) != _range(window, 1-k):
            return None
        budget = template_direct_use_budget_assessment(parent, output)
        if budget.state != EvidenceState.SUPPORTED:
            return None
        if other:
            assessment = common_member_budget_assessment(runner, other[i], window, geometry_id=output.geometry_id)
            if assessment.state != EvidenceState.SUPPORTED:
                return None
            paired.append(assessment)
        changed |= _range(old, k) != _range(window, k)
        outputs.append(output)
        budgets.append(budget)
    if not changed:
        return None
    return tuple(outputs), tuple(budgets), LongWindowReview(runner, originals, tuple(paired))


def review_long_windows(qualification, proposal, parent, runner, alternatives, batch, attempt, *, phase_bytes):
    from .template_acceptability_features import build_placement_acceptability_features
    from .template_runtime_model import photo_frame_post_gate_retained_byte_bound

    work = qualification.work
    if (parent is None or runner is None or proposal is None or not proposal.output_footprints
            or qualification.evidence is not None or qualification.scanner_stock_attempt is not None
            or work.retained_byte_bound or work.inferred_rim_work_bound or work.leader_work_bound
            or work.long_window_work_bound):
        return qualification, proposal
    matches = [item for item in alternatives if item.placement_id == runner.placement_id]
    if len(matches) != 1 or any(b.state != EvidenceState.SUPPORTED
            for p in (proposal, matches[0]) for b in p.direct_use_budget_assessments):
        return qualification, proposal
    outputs, other = proposal.output_footprints, matches[0].output_footprints
    units, temporary, retained = review_window_cost(parent, outputs, other)
    peak = photo_frame_post_gate_retained_byte_bound(batch, attempt) + phase_bytes + temporary
    if units + work.work_units > work.maximum_work_units or peak > work.maximum_temporary_bytes:
        return qualification, proposal
    work = replace(work, long_window_work_bound=units, peak_temporary_byte_bound=max(work.peak_temporary_byte_bound, peak))
    result = reconcile_long_windows(parent, outputs, runner, other)
    if result is None:
        return replace(qualification, work=work), proposal
    updated, budgets, proof = result
    features = build_placement_acceptability_features(parent, updated, budgets)
    return (replace(qualification, work=replace(work, retained_byte_bound=retained), long_window_review=proof),
            replace(proposal, output_footprints=updated, direct_use_budget_assessments=budgets,
                    acceptability_features=features))
