"""Measure the original separator needed by an already registered photo."""

from dataclasses import dataclass, replace

from ...domain import WorkspaceExtent
from .model import BoundaryAxis, BoundaryRole, QueryPurpose
from .native_frame_rails import (
    FrameRailPartialContact, FrameRailRead, frame_rail_plans, observe_frame_rail, validate_frame_rail_read,
)
from .native_support_connections import NativeSupportConnectionBudget
from .output_model import OutputBoundaryUse
from .template_direct_role_authority import DirectRoleAuthorityBasis
from .template_lattice_photo_domain import PhotoFrameSpatialDomainBasis


@dataclass(frozen=True, slots=True)
class NativeFrameContactStage:
    source_id: str
    source_extent: WorkspaceExtent
    budget: NativeSupportConnectionBudget
    planning_visits: int
    planning_bytes: int
    reads: tuple[FrameRailRead, ...]

    @property
    def proof_contacts(self):
        return tuple(read.proof for read in self.reads if isinstance(read.proof, FrameRailPartialContact))

    @property
    def value_visit_bound(self):
        return self.planning_visits + sum(read.value_visit_bound for read in self.reads)

    @property
    def retained_bytes(self):
        return 4096 + sum(read.retained_byte_bound for read in self.reads)

    @property
    def source_peak_bytes(self):
        live = self.planning_bytes + 4096
        peak = live
        for read in self.reads:
            peak = max(peak, live + read.plan.temporary_byte_bound)
            live += read.retained_byte_bound
        return self.budget.prior_retained_byte_bound + max(peak, live)

    def __post_init__(self):
        if (not self.source_id or not isinstance(self.source_extent, WorkspaceExtent)
                or not isinstance(self.budget, NativeSupportConnectionBudget)
                or self.planning_visits < 0 or self.planning_bytes < 0
                or any(not read.plan.screen_partial_pair or read.value_visit_bound > read.plan.value_visit_bound
                       for read in self.reads)
                or len({read.plan.band_id for read in self.reads}) != len(self.reads)
                or self.value_visit_bound > self.budget.maximum_value_visits
                or self.source_peak_bytes > self.budget.maximum_temporary_bytes):
            raise ValueError('scoped Frame contacts changed their source budget or original reads')


def _requested_pairs(batch):
    body = batch.lattice_domain_input
    if body is None or body.basis != PhotoFrameSpatialDomainBasis.DIRECT_LATTICE_ENVELOPE:
        return set()
    pairs = set()
    for assessment in batch.assessments:
        if not any(fit.boundary_use == OutputBoundaryUse.APERTURE_PAIR and not fit.direct_pair
                   and any(binding.role in (BoundaryRole.TOP, BoundaryRole.BOTTOM) for binding in fit.direct_bindings)
                   for fit in assessment.member_fits):
            continue
        domain = assessment.registration.scope.domain
        for native in (domain.start, domain.end):
            if (native is None or native.partial_contact is not None or native.fact is None
                    or DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR not in native.fact.bases):
                continue
            i = native.role_index
            before = i - 1 if i % 2 == 0 else i
            if not 0 <= before < len(body.fit.role_bindings) - 1:
                continue
            left, right = body.fit.role_bindings[before:before+2]
            if left is not None and right is not None:
                pair = (left.observation_id, right.observation_id)
                pairs.add(pair if body.fit.template.direction > 0 else tuple(reversed(pair)))
    return pairs


def _measure(prepared, batch, source_id, budget, observe):
    pairs = _requested_pairs(batch)
    if not pairs:
        return None
    bands = tuple(band for band in prepared.phase_input.separator_bands
                  if (band.left_edge_observation_id, band.right_edge_observation_id) in pairs)
    if not bands:
        return None
    polarity = prepared.sequence_polarity_views
    source = None if polarity is None else polarity.source
    baseline = None if source is None else source.normalization_baseline
    if baseline is None or baseline.query.purpose != QueryPurpose.SEQUENCE_BASELINE:
        return None
    query = baseline.query
    measurements = prepared.phase_input.sequence_measurement_sets
    edge_count = len(prepared.sequence_edges)
    point_count = sum(len(item.transitions) for item in measurements)
    planning = 4096 + 256 * len(bands) + 128 * (edge_count + point_count)
    metadata = 8192 + 4096 * len(bands) + 256 * (edge_count + point_count)
    if planning > budget.maximum_value_visits or metadata + 4096 > budget.remaining_temporary_bytes:
        return None
    raw = {point.transition_id: point for item in measurements if item.coverage.complete for point in item.transitions}
    edges = {edge.observation_id: edge for edge in prepared.sequence_edges}
    extent = prepared.phase_input.source_domain.source_extent
    length = extent.width if query.boundary_axis == BoundaryAxis.X else extent.height
    box = prepared.lane.domain.work_box
    plans = frame_rail_plans(bands, edges, raw, query, (box.top, box.bottom), length)
    reads = []
    remaining = budget.maximum_value_visits - planning
    live = metadata + 4096
    for original in plans:
        if original.directionless_target is not None:
            continue
        plan = replace(original, screen_partial_pair=True)
        if plan.value_visit_bound > remaining or live + plan.temporary_byte_bound > budget.remaining_temporary_bytes:
            continue
        read = observe(plan)
        reads.append(read)
        live += read.retained_byte_bound
        remaining -= read.value_visit_bound
    return NativeFrameContactStage(source_id, extent, budget, planning, metadata, tuple(reads))


def measure_native_frame_contacts(field, prepared, batch, budget):
    return _measure(prepared, batch, field.source_id, budget, lambda plan: observe_frame_rail(field, plan))


def replay_native_frame_contacts(saved, prepared, batch, source_id, budget):
    reads = iter(() if saved is None else saved.reads)

    def observe(plan):
        recorded = next(reads, None)
        if recorded is None:
            raise ValueError('scoped Frame contact omitted an admitted read')
        validate_frame_rail_read(recorded, plan)
        return recorded

    measured = _measure(prepared, batch, source_id, budget, observe)
    if measured != saved or next(reads, None) is not None:
        raise ValueError('scoped Frame contacts changed their exact native scope or read order')
