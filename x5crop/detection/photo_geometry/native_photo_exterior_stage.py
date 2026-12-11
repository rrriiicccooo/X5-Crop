"""Consume same-scope exterior contradictions in the existing Frame Cross ledger."""

from dataclasses import dataclass, replace

from .measurement_model import PhotoBoundaryMeasurementSet
from .model import BoundaryAxis, BoundaryRole, QueryPurpose
from .native_photo_exterior_front import (
    PhotoExteriorRead, measured_exterior_witness, observe_photo_exterior,
    plan_photo_exterior, replay_photo_exterior_read,
)
from .native_photo_material_membership import NativePhotoMaterialEdgeRefutation
from .template_cross_model import CrossFailureKind
from .template_measurement_plan_model import MAX_CROSS_PAIRS


@dataclass(frozen=True, slots=True)
class ScopedPhotoExteriorStage:
    source_id: str
    original_short_measurements: tuple[PhotoBoundaryMeasurementSet, ...]
    prior_peak_temporary_bytes: int
    prior_started_peak_temporary_bytes: int
    planning_visit_bound: int
    reads: tuple[PhotoExteriorRead, ...]
    edge_refutations: tuple[NativePhotoMaterialEdgeRefutation, ...]

    def __post_init__(self):
        if (not self.source_id or len(self.original_short_measurements) != 3
                or {item.query.purpose for item in self.original_short_measurements}
                   != {QueryPurpose.CROSS_BASELINE, QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR}
                or not 0 <= self.prior_started_peak_temporary_bytes <= self.prior_peak_temporary_bytes
                or self.planning_visit_bound < 8192
                or any(read.plan.source_id != self.source_id for read in self.reads)):
            raise ValueError('scoped exterior stage lost its original source or work')

    @property
    def value_visits(self):
        return self.planning_visit_bound + sum(read.plan.value_visit_bound for read in self.reads)

    @property
    def retained_bytes(self):
        return 8192 + sum(read.plan.retained_byte_bound for read in self.reads) + 4096 * len(self.edge_refutations)


def _exterior_candidates(assessment):
    cross = assessment.competition
    if (assessment.member_fits is not None or cross.failure_kind != CrossFailureKind.DIRECT_ROLE_AUTHORITY_UNAVAILABLE
            or cross.fit_groups or cross.conditional_fit_groups or not cross.support_output_eligible):
        return ()
    supported = {identity for fit in cross.enclosing_support_fits for identity in fit.bound_observation_ids}
    return tuple(observation for observation in assessment.registration.registered.observations
                 if observation.observation_id in supported)


def build_scoped_photo_exterior(collection, measurements, source_id, occupancy, observe):
    from .template_photo_frame_collection import PhotoFrameCrossFailureKind, PhotoFrameInterpretationScope
    from .template_photo_frame_cross import photo_frame_fit_members

    if (collection is None or occupancy is None
            or collection.failure_kind != PhotoFrameCrossFailureKind.MEMBER_AUTHORITY_UNAVAILABLE
            or collection.interpretation_scope != PhotoFrameInterpretationScope.RESOLVED_PHASE):
        return collection
    candidates = tuple(_exterior_candidates(assessment) for assessment in collection.assessments)
    if not any(candidates):
        return collection
    budget, work = collection.budget, collection.work
    remaining = budget.maximum_coherent_role_value_visits - work.source_value_visit_bound
    live = budget.prior_peak_temporary_bytes + collection.live_retained_byte_bound
    queries = {query for assessment, row in zip(collection.assessments, candidates, strict=True) if row
               for query in (assessment.registration.scope.original_top_query,
                             assessment.registration.scope.original_bottom_query)}
    sides = tuple(item for item in measurements if item.query in queries)
    original = tuple(item for item in measurements if item.query in queries
                     or item.query.purpose == QueryPurpose.CROSS_BASELINE and item.query.lane_id == occupancy.lane_id)
    if len(sides) != 2 or len(original) != 3 or {item.query for item in sides} != queries:
        return collection
    transitions = sum(len(item.transitions) for item in sides)
    candidate_count = sum(len(row) for row in candidates)
    planning = 8192 + 192 * (transitions + candidate_count * (occupancy.occupied_cell_count + 32))
    if planning > remaining or live + planning > budget.maximum_temporary_bytes:
        return collection
    raw = {point.transition_id: point for measurement in sides for point in measurement.transitions}
    if len(raw) != transitions:
        return collection
    remaining -= planning
    retained, peak = 8192, max(work.peak_temporary_byte_bound, live + planning)
    reads, all_refutations, assessments = [], [], []
    for assessment, observations in zip(collection.assessments, candidates, strict=True):
        registration = assessment.registration
        scope = registration.scope
        refutations, original_enclosure = [], []
        existing = {item.observation_id for item in assessment.edge_refutations}
        for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM):
            same_side = tuple(sorted((item for item in observations if item.role == role), key=lambda item: (
                -item.offset_interval_px.center if role == BoundaryRole.TOP else item.offset_interval_px.center,
                str(item.observation_id))))
            for observation in same_side:
                plan = plan_photo_exterior(scope, observation, tuple(raw.get(k) for k in observation.transition_ids),
                                           occupancy, source_id=source_id)
                witness_scratch = 4096 * (len(refutations) + len(same_side))
                if (plan is None or plan.value_visit_bound > remaining
                        or live + retained + plan.temporary_byte_bound + witness_scratch > budget.maximum_temporary_bytes):
                    continue
                read, exterior = observe(scope, plan)
                reads.append(read)
                remaining -= plan.value_visit_bound
                peak = max(peak, live + retained + plan.temporary_byte_bound + witness_scratch)
                retained += plan.retained_byte_bound
                if exterior is None:
                    continue
                original_enclosure.append(observation.observation_id)
                for alternative in same_side:
                    if alternative.observation_id in existing:
                        continue
                    witness = measured_exterior_witness(plan, alternative,
                        tuple(raw.get(k) for k in alternative.transition_ids), exterior)
                    if witness is not None:
                        refutations.append(NativePhotoMaterialEdgeRefutation(
                            scope.scope_id, role, alternative.observation_id,
                            tuple(sorted(alternative.transition_ids, key=str)), witness))
                break
        if len(original_enclosure) == 2 and refutations:
            original_enclosure = tuple(original_enclosure)
            combined = (*assessment.edge_refutations, *refutations)
            closed = photo_frame_fit_members(assessment.competition, registration, assessment.cross_input,
                material_refutations=assessment.material_refutations, edge_refutations=combined,
                independently_measured_enclosing_edges=original_enclosure)
            if closed is not None:
                all_refutations.extend(refutations)
                retained += 4096 * len(refutations)
                assessment = replace(assessment, member_fits=closed[0], group_member_indices=closed[1],
                    membership_coverage=closed[2], enclosing_member_indices=closed[3],
                    edge_refutations=combined, independently_measured_enclosing_edges=original_enclosure)
        assessments.append(assessment)
    stage = ScopedPhotoExteriorStage(source_id, original, work.peak_temporary_byte_bound,
        work.started_peak_temporary_byte_bound, planning, tuple(reads), tuple(all_refutations))
    peak = max(peak, live + stage.retained_bytes)
    failure = collection.failure_kind
    if all(item.member_fits is not None for item in assessments):
        failure = (None if sum(len(item.member_fits) for item in assessments) <= MAX_CROSS_PAIRS
                   else PhotoFrameCrossFailureKind.CROSS_BOUND_EXCEEDED)
    updated = replace(work, material_value_visit_bound=work.material_value_visit_bound + stage.value_visits,
        material_retained_byte_bound=work.material_retained_byte_bound + stage.retained_bytes,
        retained_byte_bound=work.retained_byte_bound + stage.retained_bytes,
        peak_temporary_byte_bound=peak, started_peak_temporary_byte_bound=peak)
    return replace(collection, assessments=tuple(assessments), work=updated, failure_kind=failure,
                   scoped_exterior=stage)


class ScopedPhotoExteriorReplay:
    def __init__(self, stage):
        self.reads = () if stage is None else stage.reads
        self.index = 0

    def __call__(self, scope, plan):
        if self.index >= len(self.reads):
            raise ValueError('scoped photo exterior omitted a planned original read')
        read = self.reads[self.index]
        self.index += 1
        if read.plan != plan or plan.scope_id != scope.scope_id:
            raise ValueError('scoped photo exterior changed its original read order')
        return replay_photo_exterior_read(read, plan)

    def finish(self):
        if self.index != len(self.reads):
            raise ValueError('scoped photo exterior retained an unplanned source read')


def apply_scoped_photo_exterior(collection, measurements, field, occupancy):
    def observe(scope, plan):
        source = field.source_rgb
        pixels = source if scope.original_top_query.boundary_axis == BoundaryAxis.Y else source.transpose(1, 0, 2)
        return observe_photo_exterior(pixels if plan.role == BoundaryRole.TOP else pixels[::-1], plan)

    return build_scoped_photo_exterior(collection, measurements, field.source_id, occupancy, observe)
