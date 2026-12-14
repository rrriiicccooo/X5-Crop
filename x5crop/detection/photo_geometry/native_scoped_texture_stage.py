"""Measure local texture for an otherwise incomplete original Frame ledger."""

from dataclasses import dataclass, replace

import numpy as np
from scipy.spatial import ConvexHull, QhullError

from ...domain import FiniteInterval, ObservationId
from .measurement_model import PhotoBoundaryMeasurementSet
from .model import BoundaryAxis, BoundaryEvidenceState, BoundaryRole, MINIMUM_INDEPENDENT_SUPPORT_REGIONS
from .model import QueryPurpose, independent_spatial_support_count
from .native_carrier_extent import CarrierExteriorObservation, CarrierExteriorPlan, carrier_exterior_plan, observe_carrier_extent
from .native_film_material import NativeFilmMaterialReference, _sample_interior_windows, _strict_interior_windows
from .native_photo_material_membership import (
    NativePhotoMaterialEdgeRefutation, NativePhotoMaterialGroupRefutation,
    _group_raw_ids, _unanchored, _unpack, _witness_groups,
)
from .native_scoped_photo_texture import (
    MeasuredPhotoFront, ScopedPhotoFilmReference, ScopedPhotoTextureObservation,
    measure_scoped_photo_texture,
)
from .observation_types import SeparatorMaterialPolarity


@dataclass(frozen=True, slots=True)
class ScopedPhotoTextureAttempt:
    scope_id: str
    donor_query_id: str
    donor_band_id: ObservationId
    donor_value_visits: int
    donor_temporary_bytes: int
    donor_retained_bytes: int
    donor: ScopedPhotoFilmReference | None
    carrier_plan: CarrierExteriorPlan | None
    carrier: CarrierExteriorObservation | None
    texture: tuple[ScopedPhotoTextureObservation, ...] = ()
    group_refutations: tuple[NativePhotoMaterialGroupRefutation, ...] = ()
    edge_refutations: tuple[NativePhotoMaterialEdgeRefutation, ...] = ()

    @property
    def value_visits(self):
        return (self.donor_value_visits + (0 if self.carrier_plan is None else self.carrier_plan.value_visit_bound)
                + sum(item.plan.maximum_value_visits for item in self.texture))

    @property
    def retained_bytes(self):
        return (8192 + self.donor_retained_bytes
                + (0 if self.carrier is None else self.carrier.retained_byte_bound)
                + sum(item.retained_bytes for item in self.texture)
                + 4096 * (len(self.group_refutations) + len(self.edge_refutations)))


@dataclass(frozen=True, slots=True)
class ScopedPhotoTextureStage:
    source_id: str
    original_short_measurements: tuple[PhotoBoundaryMeasurementSet, ...]
    prior_peak_temporary_bytes: int
    prior_started_peak_temporary_bytes: int
    attempts: tuple[ScopedPhotoTextureAttempt, ...]

    def __post_init__(self):
        if (not self.source_id or not self.attempts
                or len(self.original_short_measurements) != 3
                or {item.query.purpose for item in self.original_short_measurements}
                   != {QueryPurpose.CROSS_BASELINE, QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR}
                or not 0 <= self.prior_started_peak_temporary_bytes <= self.prior_peak_temporary_bytes
                or len({item.scope_id for item in self.attempts}) != len(self.attempts)):
            raise ValueError("short-edge texture stage lost its original queries or work")

    @property
    def value_visits(self):
        return sum(item.value_visits for item in self.attempts)

    @property
    def retained_bytes(self):
        return sum(item.retained_bytes for item in self.attempts)


def _raw_role_targets(assessment, role):
    registration = assessment.registration
    groups = _group_raw_ids(registration, _unanchored(registration, role))
    observations = {item.observation_id: item for item in registration.registered.observations}
    cross = assessment.competition
    fitted = tuple(group.fit for group in (*cross.fit_groups, *cross.conditional_fit_groups))
    unknown = {binding.observation_id for fit in (*fitted, *cross.enclosing_support_fits)
               for binding in fit.direct_bindings if binding.role == role and binding.physical_line_region is None
               and binding.measurement_scope_id == registration.scope.scope_id
               and binding.observation_id in observations}
    edges = tuple(observations[identity] for identity in sorted(unknown, key=str))
    raw_ids = {identity for _, _, raw in groups for identity in raw}
    raw_ids.update(identity for edge in edges for identity in edge.transition_ids)
    return tuple(sorted(raw_ids, key=str)), edges


def _unfitted_group_targets(assessment, role):
    """Only raw peaks independent of every retained fitted use may witness an unanchored group."""
    registration = assessment.registration
    cross = assessment.competition
    fitted = tuple(group.fit for group in (*cross.fit_groups, *cross.conditional_fit_groups))
    protected = {binding.observation_id for fit in (*fitted, *cross.enclosing_support_fits)
                 for binding in fit.direct_bindings if binding.role == role}
    excluded = {identity for item in registration.registered.observations if item.observation_id in protected
                for identity in item.transition_ids}
    groups = _group_raw_ids(registration, _unanchored(registration, role))
    return tuple(sorted({identity for _, _, raw in groups for identity in raw} - excluded, key=str))


def _donor_plan(shape, scope, before, after, measurements, bands):
    domain = scope.domain
    for near, far in ((domain.end, after.domain.start), (before.domain.end, domain.start)):
        if near is None or far is None:
            continue
        originals = {item.observation.observation_id: item.observation for item in (near, far)}
        possible = tuple(band for band in bands if band.evidence_state == BoundaryEvidenceState.SUPPORT
                         and band.material_polarity == SeparatorMaterialPolarity.DARK
                         and {band.left_edge_observation_id, band.right_edge_observation_id} == originals.keys())
        if len(possible) != 1:
            continue
        band, = possible
        for measurement in measurements:
            if measurement.query.boundary_axis != domain.width_axis or not measurement.coverage.complete:
                continue
            raw = {point.transition_id: point for point in measurement.transitions}
            windows = _strict_interior_windows(shape, band, originals, raw, 0)
            lattice = measurement.query.trace_positions_px
            traces = tuple(window[2] for window in windows)
            if independent_spatial_support_count(lattice, traces) >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS:
                return measurement.query.query_id, band.observation_id, windows
    return None


def _observed_front(source_id, scope, carrier, role):
    plan = carrier.plan
    side, evidence, query = ((plan.bottom, carrier.bottom, scope.original_bottom_query)
                             if role == BoundaryRole.BOTTOM else (plan.top, carrier.top, scope.original_top_query))
    first, stop = plan.source_trace_interval
    mask = _unpack(evidence.transition_mask_hex,
                   (side.row_count - 2 * side.kernel_width + 1, (stop - first) // plan.cell_size))
    inwardmost = int(np.flatnonzero(mask.any(axis=1))[-1]) + side.kernel_width
    position = (plan.source_normal_length - 1 - inwardmost - .5 if role == BoundaryRole.BOTTOM else inwardmost + .5)
    anchors = tuple(identity for identity, cell in plan.external_trace_cells if cell in evidence.exterior_anchor_cells)
    return MeasuredPhotoFront(source_id, scope.domain.source_extent, scope.scope_id, query.query_id, role,
                              FiniteInterval(first - .5, stop - .5), position, anchors)


class SourceTextureMeasurement:
    """The three raw reads authorized by the scoped proof plan."""

    def __init__(self, field):
        self.field = field

    def donor(self, scope, query_id, band_id, windows):
        source = self.field.source_rgb
        pixels = source if scope.domain.width_axis == BoundaryAxis.Y else source.transpose(1, 0, 2)
        cores = _sample_interior_windows(pixels, windows, 0)
        colors = np.asarray([color for core in cores for color in core.transverse_median_rgb], dtype=np.float64)
        try:
            planes = tuple(tuple(map(float, row)) for row in ConvexHull(colors).equations)
        except (ValueError, QhullError):
            return None
        return ScopedPhotoFilmReference(self.field.source_id, self.field.source_extent, band_id, query_id,
                                        NativeFilmMaterialReference(0, cores, planes))

    def carrier(self, scope, plan):
        source = self.field.source_rgb
        pixels = source if scope.original_top_query.boundary_axis == BoundaryAxis.Y else source.transpose(1, 0, 2)
        return observe_carrier_extent(pixels, plan)

    def texture(self, registration, measurement, role, occupancy, front, donor, raw_ids, remaining, memory):
        return measure_scoped_photo_texture(
            self.field.source_rgb, registration, measurement, role, occupancy, front, donor, raw_ids,
            source_id=self.field.source_id, maximum_value_visits=remaining, maximum_temporary_bytes=memory,
        )


def _read_attempt(collection, index, measurements, bands, source_id, occupancy, remaining, memory, observer):
    if not 0 < index < len(collection.assessments) - 1:
        return None
    assessment = collection.assessments[index]
    registration = assessment.registration
    scope = registration.scope
    interior = scope.domain.common_interior_px
    if interior is None:
        return None
    targets = tuple((role, *_raw_role_targets(assessment, role)) for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM))
    if not any(raw_ids for _, raw_ids, _ in targets):
        return None
    before, after = (collection.assessments[item].registration.scope for item in (index - 1, index + 1))
    extent = scope.domain.source_extent
    axes = extent.height, extent.width
    sequence_shape = axes if scope.domain.width_axis == BoundaryAxis.Y else axes[::-1]
    donor_plan = _donor_plan(sequence_shape, scope, before, after, measurements, bands)
    if donor_plan is None:
        return None
    query_id, band_id, windows = donor_plan
    count = sum(stop - first for _, _, _, first, stop in windows)
    visits = 24 * count + 64 * count**2
    retained = 4096 + 1024 * count
    temporary = retained + 64 * count
    # Captured geometry and any emitted edge/group facts coexist with pixel scratch.
    fact_count = sum(len(_unanchored(registration, role)) + len(edges) for role, _, edges in targets)
    memory -= 8192 + 4096 * fact_count
    if visits > remaining or temporary > memory:
        return None
    attempt = ScopedPhotoTextureAttempt(scope.scope_id, query_id, band_id, visits, temporary, retained, None, None, None)
    remaining -= visits
    memory -= retained
    donor = observer.donor(scope, query_id, band_id, windows)
    if donor is None:
        return attempt
    attempt = replace(attempt, donor=donor)
    normal = FiniteInterval(min(item.minimum for item in scope.original_top_query.search_intervals_px),
                            max(item.maximum for item in scope.original_bottom_query.search_intervals_px))
    carrier_shape = axes if scope.original_top_query.boundary_axis == BoundaryAxis.Y else axes[::-1]
    left, right = scope.domain.projected_boundaries_px
    lower, upper = max(-.5, left.minimum), min(carrier_shape[1] - .5, right.maximum)
    if lower >= upper:
        return attempt
    carrier_span = FiniteInterval(lower, upper)
    plan = carrier_exterior_plan(carrier_shape, carrier_span, normal, scope, adjoining=(before, after))
    carrier = None
    if plan is None:
        targets = tuple((role, _unfitted_group_targets(assessment, role), ()) for role, _, _ in targets)
    else:
        if plan.value_visit_bound > remaining or plan.temporary_byte_bound > memory:
            return attempt
        carrier = observer.carrier(scope, plan)
        attempt = replace(attempt, carrier_plan=plan, carrier=carrier)
        if carrier is None:
            return attempt
        remaining -= plan.value_visit_bound
        memory -= carrier.retained_byte_bound
    by_query = {item.query.query_id: item for item in measurements}
    reads, groups, edges = [], [], []
    for role, raw_ids, observations in targets:
        if not raw_ids:
            continue
        front = None if carrier is None else _observed_front(source_id, scope, carrier, role)
        query = scope.original_top_query if role == BoundaryRole.TOP else scope.original_bottom_query
        measurement = by_query[query.query_id]
        observed = observer.texture(registration, measurement, role, occupancy, front, donor, raw_ids, remaining, memory)
        if observed is None:
            continue
        reads.append(observed)
        remaining -= observed.plan.maximum_value_visits
        memory -= observed.retained_bytes
        crossings = tuple(witness.crossing for witness in observed.witnesses)
        groups.extend(_witness_groups(registration, role, crossings))
        crossed = {item.window.raw_id for item in crossings}
        for edge in observations:
            points = tuple(sorted(edge.transition_ids, key=str))
            witness = next((identity for identity in points if identity in crossed), None)
            if witness is not None:
                edges.append(NativePhotoMaterialEdgeRefutation(scope.scope_id, role, edge.observation_id, points, witness))
    return replace(attempt, texture=tuple(reads), group_refutations=tuple(groups), edge_refutations=tuple(edges))


def build_scoped_photo_texture(collection, measurements, bands, source_id, occupancy, observer):
    from .template_measurement_plan_model import MAX_CROSS_PAIRS
    from .template_photo_frame_collection import PhotoFrameCrossFailureKind, PhotoFrameInterpretationScope
    from .template_photo_frame_cross import photo_frame_fit_members

    if (collection is None or occupancy is None
            or collection.failure_kind != PhotoFrameCrossFailureKind.MEMBER_AUTHORITY_UNAVAILABLE
            or collection.interpretation_scope != PhotoFrameInterpretationScope.RESOLVED_PHASE):
        return collection
    budget, work = collection.budget, collection.work
    remaining = budget.maximum_coherent_role_value_visits - work.source_value_visit_bound
    live = budget.prior_peak_temporary_bytes + collection.live_retained_byte_bound
    retained, peak = 0, work.peak_temporary_byte_bound
    attempts, assessments = [], []
    legacy = () if collection.material_membership is None else collection.material_membership.attempts
    for index, assessment in enumerate(collection.assessments):
        attempt = None
        if assessment.member_fits is None:
            attempt = _read_attempt(collection, index, measurements, bands, source_id, occupancy,
                                    remaining, budget.maximum_temporary_bytes - live - retained, observer)
        if attempt is not None:
            attempts.append(attempt)
            remaining -= attempt.value_visits
            current = attempt.donor_retained_bytes
            peak = max(peak, live + retained + attempt.donor_temporary_bytes)
            if attempt.carrier_plan is not None:
                peak = max(peak, live + retained + current + attempt.carrier_plan.temporary_byte_bound)
            if attempt.carrier is not None:
                current += attempt.carrier.retained_byte_bound
            for item in attempt.texture:
                peak = max(peak, live + retained + current + item.plan.maximum_temporary_bytes)
                current += item.retained_bytes
            retained += attempt.retained_bytes
            groups = tuple(dict.fromkeys((*(
                proof for previous in legacy if previous.plan.scope_id == attempt.scope_id for proof in previous.refutations
            ), *attempt.group_refutations)))
            if groups or attempt.edge_refutations:
                result = photo_frame_fit_members(assessment.competition, assessment.registration, assessment.cross_input,
                                                 material_refutations=groups, edge_refutations=attempt.edge_refutations)
                if result is not None:
                    fits, mapping, coverage, enclosing = result
                    assessment = replace(assessment, member_fits=fits, group_member_indices=mapping,
                                         membership_coverage=coverage, enclosing_member_indices=enclosing,
                                         material_refutations=groups, edge_refutations=attempt.edge_refutations)
        assessments.append(assessment)
    if not attempts:
        return collection
    attempted_scopes = {item.scope_id for item in attempts}
    short_queries = {query.query_id for scope in collection.frame_scopes if scope.scope_id in attempted_scopes
                     for query in (scope.original_top_query, scope.original_bottom_query)}
    short_measurements = tuple(sorted((item for item in measurements if item.query.query_id in short_queries
                                       or item.query.purpose == QueryPurpose.CROSS_BASELINE),
                                     key=lambda item: item.query.query_id))
    stage = ScopedPhotoTextureStage(source_id, short_measurements, work.peak_temporary_byte_bound,
                                    work.started_peak_temporary_byte_bound, tuple(attempts))
    peak = max(peak, live + retained)
    if peak > budget.maximum_temporary_bytes:
        raise ValueError("scoped texture exceeded its complete Frame memory allowance")
    complete = all(item.member_fits is not None for item in assessments)
    failure = collection.failure_kind
    if complete:
        failure = (None if sum(len(item.member_fits) for item in assessments) <= MAX_CROSS_PAIRS
                   else PhotoFrameCrossFailureKind.CROSS_BOUND_EXCEEDED)
    updated = replace(work, material_value_visit_bound=work.material_value_visit_bound + stage.value_visits,
                      material_retained_byte_bound=work.material_retained_byte_bound + retained,
                      retained_byte_bound=work.retained_byte_bound + retained,
                      peak_temporary_byte_bound=peak, started_peak_temporary_byte_bound=peak)
    return replace(collection, assessments=tuple(assessments), work=updated, failure_kind=failure, scoped_texture=stage)


def apply_scoped_photo_texture(collection, lane, field, occupancy):
    return build_scoped_photo_texture(
        collection, lane.measurement_sets, lane.phase_input.separator_bands,
        field.source_id, occupancy, SourceTextureMeasurement(field),
    )
