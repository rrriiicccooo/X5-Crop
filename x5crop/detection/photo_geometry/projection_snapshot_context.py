"""Admit optional numeric provenance inside the original source work pool."""

from .template_model import MAX_TEMPLATE_FIT_PASSES
from .template_phase_fitting import phase_lattice_fit_cache_bytes
from .template_projection_snapshots import ProjectionSnapshotPlan, _SNAPSHOT_HEADER_BYTES


def competing_contact_prior_peak(earlier_measurement_peak, snapshot_plan, captured_snapshot_peak):
    snapshot_bytes = max(captured_snapshot_peak, _SNAPSHOT_HEADER_BYTES if snapshot_plan.admitted else 0)
    return earlier_measurement_peak + snapshot_plan.original_phase_memory_bound + snapshot_bytes


def projection_snapshot_plan(inputs, work, pixel_bounds):
    """Reserve the existing phase envelope before retaining any extra state.

    Counts come from registered inputs, before traversing a fit or trace body.
    No candidate, fit pass, pixel query or source limit is added. The optional
    portfolio owns its storage separately from the unchanged phase scopes.
    """
    if (not inputs.sequence_measurement_sets
            or not (inputs.overlap_edge_pair_observations or inputs.separator_bands)):
        return None
    roles = len(inputs.template.roles)
    observations = min(inputs.max_observations,
                       len(inputs.observations) + 2 * len(inputs.separator_bands))
    seeds = max(1, observations) * max(6, roles)
    queries = len(inputs.sequence_measurement_sets)
    traces = sum(len(item.query.trace_positions_px) for item in inputs.sequence_measurement_sets)
    seed_peak = 2 * seeds * roles * 32 + 16 * seeds + 64
    coverage = (4096 + 128 * traces
                + (6 * (inputs.template.count - 1) + 1)
                * (256 + traces * (512 + 128 * queries)))
    topology = 128 * (observations + len(inputs.separator_bands)
                      + len(inputs.overlap_edge_pair_observations) + inputs.template.count - 1)
    producer_peak = (max(
        seed_peak + seeds * roles * 96 + phase_lattice_fit_cache_bytes(roles, 16),
        seeds * roles * 128, coverage + topology, 512 + 768 * observations)
        + roles * 128 + 8 * seeds + 1024 + 288 * observations)
    # The old aggregate retains each scope plus the largest producer peak.
    # Its original fixed allowance also covers local post-fit preparation.
    phase_envelope = (MAX_TEMPLATE_FIT_PASSES * 128 * seeds * roles
                      + max(32 * 1024 * 1024, producer_peak))
    prior = work.late_stage_peak_temporary_bytes
    return ProjectionSnapshotPlan(
        maximum_value_visits=max(0, pixel_bounds.max_pixel_queries
            - work.pixel_query_count - work.peak_source_value_visit_bound),
        maximum_retained_bytes=max(0, pixel_bounds.max_peak_temporary_bytes - prior - phase_envelope),
        maximum_snapshot_count=MAX_TEMPLATE_FIT_PASSES * seeds,
        planning_value_visits=4096 + 128 * (observations + roles + queries + traces),
        prior_source_peak_bytes=prior,
        original_phase_memory_bound=phase_envelope,
    )
