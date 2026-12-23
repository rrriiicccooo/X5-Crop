"""Read original film stock and consume a signed photo-front contradiction."""

from dataclasses import dataclass, replace

from ...domain import ObservationId
from .measurement_model import PhotoBoundaryMeasurementSet
from .model import BoundaryAxis, BoundaryEvidenceState, BoundaryRole, QueryPurpose
from .model import SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count
from .native_film_material import _strict_interior_windows
from .native_photo_material_membership import NativePhotoMaterialEdgeRefutation
from .native_photo_stock_front import StockFrontObservation, measure_stock_front, plan_stock_front, stock_rgb_limits
from .native_scoped_photo_texture import ScopedPhotoFilmReference
from .native_scoped_texture_stage import SourceTextureMeasurement
from .observation_types import SeparatorBandMeasurementBasis, SeparatorMaterialPolarity
from .template_cross_model import CrossFailureKind


@dataclass(frozen=True, slots=True)
class StockFrontAttempt:
    scope_id: str
    donor_query_id: str
    donor_band_id: ObservationId
    donor_count: int
    donor: ScopedPhotoFilmReference | None
    reads: tuple[StockFrontObservation, ...] = ()

    @property
    def donor_visits(self):
        return 24 * self.donor_count + 64 * self.donor_count**2

    @property
    def donor_retained_bytes(self):
        return 8192 + 1024 * self.donor_count

    @property
    def donor_temporary_bytes(self):
        return self.donor_retained_bytes + 64 * self.donor_count

    @property
    def value_visits(self):
        return self.donor_visits + sum(read.plan.value_visit_bound for read in self.reads)

    @property
    def retained_bytes(self):
        return self.donor_retained_bytes + sum(read.plan.retained_byte_bound for read in self.reads)


@dataclass(frozen=True, slots=True)
class ScopedStockFrontStage:
    source_id: str
    original_short_measurements: tuple[PhotoBoundaryMeasurementSet, ...]
    width_limited_ordinals: tuple[int, ...]
    prior_peak_temporary_bytes: int
    prior_started_peak_temporary_bytes: int
    planning_visits: int
    attempts: tuple[StockFrontAttempt, ...]
    edge_refutations: tuple[NativePhotoMaterialEdgeRefutation, ...]

    def __post_init__(self):
        if (not self.source_id or not self.attempts or not self.width_limited_ordinals
                or self.width_limited_ordinals != tuple(sorted(set(self.width_limited_ordinals)))
                or len(self.original_short_measurements) != 3
                or {item.query.purpose for item in self.original_short_measurements}
                   != {QueryPurpose.CROSS_BASELINE, QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR}
                or not 0 <= self.prior_started_peak_temporary_bytes <= self.prior_peak_temporary_bytes
                or len({attempt.scope_id for attempt in self.attempts}) != len(self.attempts)
                or self.planning_visits < 8192):
            raise ValueError('stock-side front changed its original scopes, measurements or work')

    @property
    def value_visits(self):
        return self.planning_visits + sum(attempt.value_visits for attempt in self.attempts)

    @property
    def retained_bytes(self):
        return 8192 + sum(attempt.retained_bytes for attempt in self.attempts) + 4096 * len(self.edge_refutations)


def _registered_stock_bands(polarity, bands):
    if polarity is None or polarity.source is None or polarity.source.normalization_baseline is None:
        return ()
    edges = {edge.observation_id: edge for edge in
             (polarity.coherent_role_projection or polarity.baseline_observations)}
    return tuple((band, edges[band.left_edge_observation_id], edges[band.right_edge_observation_id])
                 for band in bands if band.evidence_state == BoundaryEvidenceState.SUPPORT
                 and band.material_polarity == SeparatorMaterialPolarity.DARK
                 and band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE
                 and band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
                 and band.left_edge_observation_id in edges and band.right_edge_observation_id in edges)


def stock_front_applicable(collection, polarity, bands, occupancy):
    from .template_photo_frame_collection import PhotoFrameInterpretationScope

    return (collection is not None and collection.complete and occupancy is not None
            and collection.interpretation_scope == PhotoFrameInterpretationScope.RESOLVED_PHASE
            and any(item.competition.failure_kind == CrossFailureKind.NON_EQUIVALENT_FITS
                    for item in collection.assessments)
            and bool(_registered_stock_bands(polarity, bands)))


def stock_front_width_limits(output, collection):
    if output is None or output.failure is not None or output.budget_supported:
        return ()
    limited = []
    for assessment, footprint in zip(collection.assessments, output.output_footprints, strict=True):
        if assessment.competition.failure_kind != CrossFailureKind.NON_EQUIVALENT_FITS:
            continue
        domain = assessment.registration.scope.domain
        axis = int(domain.width_axis == BoundaryAxis.Y)
        coordinates = tuple(point[axis] for point in footprint.mandatory_source_footprint)
        if max(coordinates) - min(coordinates) > footprint.fixed_size.maximum_width_px:
            limited.append(domain.frame_ordinal)
    return tuple(limited)


def _stock_donor(scope, raw_sources, bands):
    extent, axis = scope.domain.source_extent, scope.domain.width_axis
    shape = (extent.height, extent.width) if axis == BoundaryAxis.Y else (extent.width, extent.height)
    center = scope.domain.common_interior_px.center
    ordered = sorted(bands, key=lambda row: (
        abs(center - (row[1].canonical_position_px + row[2].canonical_position_px) * .5), str(row[0].observation_id)))
    for band, left, right in ordered:
        edges = {edge.observation_id: edge for edge in (left, right)}
        for query, raw in raw_sources:
            if query.boundary_axis != axis:
                continue
            windows = _strict_interior_windows(shape, band, edges, raw, 0)
            if independent_spatial_support_count(query.trace_positions_px,
                    tuple(window[2] for window in windows)) == SPATIAL_SUPPORT_REGION_COUNT:
                return query.query_id, band.observation_id, windows
    return None


def apply_stock_front_refutations(assessment, refutations):
    from .template_photo_frame_cross import photo_frame_fit_members

    fit_members = photo_frame_fit_members(assessment.competition, assessment.registration, assessment.cross_input,
        material_refutations=assessment.material_refutations, edge_refutations=refutations,
        independently_measured_enclosing_edges=assessment.independently_measured_enclosing_edges)
    if fit_members is None:
        return None
    fits, mapping, coverage, enclosing = fit_members
    return replace(assessment, member_fits=fits, group_member_indices=mapping, membership_coverage=coverage,
                   enclosing_member_indices=enclosing, edge_refutations=refutations)


def build_scoped_stock_front(collection, measurements, polarity, bands, source_id, occupancy,
                             width_limited_ordinals, observer):
    if not width_limited_ordinals or not stock_front_applicable(collection, polarity, bands, occupancy):
        return collection
    budget, work = collection.budget, collection.work
    remaining = budget.maximum_coherent_role_value_visits - work.source_value_visit_bound
    live = budget.prior_peak_temporary_bytes + collection.live_retained_byte_bound
    memory = budget.maximum_temporary_bytes - live
    original = tuple(item for item in measurements if item.query.lane_id == occupancy.lane_id
                     and item.query.purpose in (QueryPurpose.CROSS_BASELINE, QueryPurpose.TOP_CORRIDOR,
                                                QueryPurpose.BOTTOM_CORRIDOR))
    if len(original) != 3:
        return collection
    by_query = {item.query: item for item in original}
    stock_bands = _registered_stock_bands(polarity, bands)
    source = polarity.source
    source_measurements = tuple(item for item in (source.normalization_baseline, *source.measurements)
                                if item.coverage.complete)
    planning = 8192 + 128 * (
        sum(len(item.transitions) for item in source_measurements)
        + len(width_limited_ordinals) * len(source_measurements)
          * sum(len(left.transition_ids) + len(right.transition_ids) for _, left, right in stock_bands)
        + sum(len(item.transitions) for item in original)
        + occupancy.occupied_cell_count * sum(len(collection.assessments[i-1].member_fits)
                                               for i in width_limited_ordinals))
    if planning > remaining or planning > memory:
        return collection
    remaining -= planning
    raw_sources = tuple((item.query, {str(point.transition_id): point for point in item.transitions})
                        for item in source_measurements)
    attempts, refutations = [], []
    assessments = list(collection.assessments)
    retained, peak = 8192, max(work.peak_temporary_byte_bound, live + planning)
    for ordinal in width_limited_ordinals:
        assessment = assessments[ordinal - 1]
        scope = assessment.registration.scope
        if scope.domain.frame_ordinal != ordinal:
            raise ValueError('stock-side front left its original photo ordinal')
        if scope.domain.common_interior_px is None:
            continue
        plans = tuple(plan for role, query in ((BoundaryRole.TOP, scope.original_top_query),
                                               (BoundaryRole.BOTTOM, scope.original_bottom_query))
                      if query in by_query and (plan := plan_stock_front(
                          source_id, assessment, by_query[query], role, occupancy)) is not None)
        if not plans or (donor_plan := _stock_donor(scope, raw_sources, stock_bands)) is None:
            continue
        query_id, band_id, windows = donor_plan
        count = sum(last - first for _, _, _, first, last in windows)
        attempt = StockFrontAttempt(scope.scope_id, query_id, band_id, count, None)
        if (attempt.donor_visits > remaining or retained + attempt.donor_temporary_bytes > memory
                or not any(attempt.donor_visits + plan.value_visit_bound <= remaining
                           and retained + attempt.donor_retained_bytes + plan.temporary_byte_bound <= memory
                           for plan in plans)):
            continue
        donor = observer.donor(scope, query_id, band_id, windows)
        remaining -= attempt.donor_visits
        peak = max(peak, live + retained + attempt.donor_temporary_bytes)
        retained += attempt.donor_retained_bytes
        reads = []
        for plan in plans if donor is not None else ():
            if (plan.value_visit_bound > remaining or retained + plan.temporary_byte_bound > memory):
                continue
            read = observer.front(plan, donor.reference)
            reads.append(read)
            remaining -= plan.value_visit_bound
            peak = max(peak, live + retained + plan.temporary_byte_bound)
            retained += plan.retained_byte_bound
        attempts.append(replace(attempt, donor=donor, reads=tuple(reads)))
        existing = {item.observation_id for item in assessment.edge_refutations}
        proved = tuple(proof for read in reads for proof in read.refutations if proof.observation_id not in existing)
        if proved and (updated := apply_stock_front_refutations(
                assessment, (*assessment.edge_refutations, *proved))) is not None:
            assessments[ordinal - 1] = updated
            refutations.extend(proved)
            retained += 4096 * len(proved)
            # Rebuild the joint window and reserve the remaining source reads
            # before using an overflow predicted by the older geometry.
            break
    if not attempts:
        return collection
    stage = ScopedStockFrontStage(source_id, original, width_limited_ordinals, work.peak_temporary_byte_bound,
                                  work.started_peak_temporary_byte_bound, planning, tuple(attempts), tuple(refutations))
    peak = max(peak, live + retained)
    if retained != stage.retained_bytes or peak > budget.maximum_temporary_bytes:
        raise ValueError('stock-side front exceeded its original Frame work allowance')
    updated = replace(work, material_value_visit_bound=work.material_value_visit_bound + stage.value_visits,
        material_retained_byte_bound=work.material_retained_byte_bound + retained,
        retained_byte_bound=work.retained_byte_bound + retained,
        peak_temporary_byte_bound=peak, started_peak_temporary_byte_bound=peak)
    return replace(collection, assessments=tuple(assessments), work=updated, scoped_stock_front=stage)


class SourceStockFrontMeasurement(SourceTextureMeasurement):
    def front(self, plan, reference):
        return measure_stock_front(self.field.source_rgb, plan, stock_rgb_limits(reference))
