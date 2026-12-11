"""Replay the original Frame plan, paid texture inputs and native refutations."""

from dataclasses import replace

import numpy as np
from scipy.spatial import ConvexHull, QhullError

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.native_carrier_extent import (
    CarrierExteriorPlan, validate_carrier_extent,
)
from x5crop.detection.photo_geometry.native_scoped_photo_texture import (
    plan_scoped_photo_texture, validate_recorded_scoped_photo_texture,
)
from x5crop.detection.photo_geometry.native_scoped_texture_stage import build_scoped_photo_texture
from x5crop.detection.photo_geometry.native_scoped_carrier_extent import (
    ScopedCarrierExtentRead, scoped_carrier_extent_plan, validate_scoped_carrier_extent,
)
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.observation_types import SeparatorBandObservation
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof
from x5crop.detection.photo_geometry.template_photo_frame_collection import PhotoFrameCrossFailureKind
from x5crop.detection.photo_geometry.template_photo_frame_cross import photo_frame_fit_members
from x5crop.detection.photo_geometry.transition_peak_validation import validate_peak_source_measurements
from .scoped_photo_exterior_validation import replay_scoped_photo_exterior, separate_scoped_photo_exterior


class _ReportedTextureMeasurement:
    def __init__(self, stage, source_extent):
        self.stage = stage
        self.source_extent = source_extent
        self.by_scope = {item.scope_id: item for item in stage.attempts}
        self.visited_donors = set()
        self.visited_carriers = set()
        self.visited_queries = set()

    def donor(self, scope, query_id, band_id, windows):
        attempt = self.by_scope.get(scope.scope_id)
        if (attempt is None or scope.scope_id in self.visited_donors
                or (attempt.donor_query_id, attempt.donor_band_id) != (query_id, band_id)):
            raise ValueError("short-edge texture changed the independently registered stock read")
        self.visited_donors.add(scope.scope_id)
        donor = attempt.donor
        if donor is None:
            return None
        reference = donor.reference
        if ((donor.source_id, donor.source_extent, donor.query_id, donor.band_id)
                != (self.stage.source_id, self.source_extent, query_id, band_id)
                or reference.radius_px != 0 or len(reference.cores) != len(windows)):
            raise ValueError("short-edge texture borrowed a different original film band")
        for core, window in zip(reference.cores, windows, strict=True):
            if ((core.left_id, core.right_id, core.trace, *core.coordinate_range) != window
                    or len(core.transverse_median_rgb) != window[-1] - window[-2]
                    or any(len(row) != 3 or any(type(code) is not int or not 0 <= code <= 65535 for code in row)
                           for row in core.transverse_median_rgb)):
                raise ValueError("short-edge film reference changed the full original pixels or peaks")
        colors = np.asarray([row for core in reference.cores for row in core.transverse_median_rgb], dtype=float)
        try:
            planes = tuple(tuple(map(float, row)) for row in ConvexHull(colors).equations)
        except (ValueError, QhullError) as error:
            raise ValueError("short-edge stock has no measured color hull") from error
        if planes != reference.planes:
            raise ValueError("short-edge stock changed its measured hull")
        return donor

    def carrier(self, scope, plan):
        attempt = self.by_scope.get(scope.scope_id)
        if attempt is None or attempt.carrier_plan != plan or scope.scope_id in self.visited_carriers:
            raise ValueError("short-edge texture changed the original carrier request")
        self.visited_carriers.add(scope.scope_id)
        if attempt.carrier is not None:
            validate_carrier_extent(attempt.carrier, plan)
        return attempt.carrier

    def texture(self, registration, measurement, role, occupancy, front, donor, raw_ids, remaining, memory):
        plan = plan_scoped_photo_texture(registration, measurement, role, occupancy, front, donor, raw_ids)
        if plan is None or plan.maximum_value_visits > remaining or plan.maximum_temporary_bytes > memory:
            return None
        scope = registration.scope.scope_id
        values = tuple(item for item in self.by_scope[scope].texture if item.plan.role == role)
        if len(values) != 1 or (scope, role) in self.visited_queries:
            raise ValueError("short-edge texture omitted its paid original window measurement")
        observation, = values
        validate_recorded_scoped_photo_texture(
            observation, registration, measurement, role, occupancy, front, donor, raw_ids,
            source_id=self.stage.source_id, maximum_value_visits=remaining, maximum_temporary_bytes=memory,
        )
        self.visited_queries.add((scope, role))
        return observation

    def finish(self):
        if (self.visited_donors != self.by_scope.keys()
                or self.visited_carriers != {scope for scope, item in self.by_scope.items() if item.carrier_plan is not None}
                or self.visited_queries != {(scope, observation.plan.role) for scope, attempt in self.by_scope.items()
                                            for observation in attempt.texture}):
            raise ValueError("short-edge texture report added a measurement outside the original plan")


def replay_scoped_photo_texture(collection, stage, measurements, bands, source_id, source_extent, occupancy):
    if stage is None:
        return collection
    if stage.source_id != source_id or occupancy is None:
        raise ValueError("short-edge texture changed its original TIFF or occupied cells")
    originals = {item.query.query_id: item for item in measurements}
    if any(originals.get(item.query.query_id) != item for item in stage.original_short_measurements):
        raise ValueError("short-edge texture changed the original registered short-axis queries")
    validate_peak_source_measurements(stage.original_short_measurements, source_id=source_id, source_extent=source_extent)
    observer = _ReportedTextureMeasurement(stage, source_extent)
    replayed = build_scoped_photo_texture(collection, measurements, bands, source_id, occupancy, observer)
    observer.finish()
    if replayed.scoped_texture != stage:
        raise ValueError("short-edge texture changed the full original measured work or refutations")
    return replayed


def separate_original_membership(collection):
    """Recover the already paid original collection before the scoped raw read."""
    stage = collection.scoped_texture
    if stage is None:
        return collection
    attempted = {item.scope_id for item in stage.attempts}
    legacy = () if collection.material_membership is None else collection.material_membership.attempts
    assessments = []
    for item in collection.assessments:
        scope_id = item.registration.scope.scope_id
        if scope_id in attempted:
            refs = tuple(proof for attempt in legacy if attempt.plan.scope_id == scope_id for proof in attempt.refutations)
            if photo_frame_fit_members(item.competition, item.registration, item.cross_input,
                                       material_refutations=refs) is not None:
                raise ValueError("short-edge texture borrowed an already complete original Frame")
            item = replace(item, member_fits=None, group_member_indices=((), ()), membership_coverage=None,
                           enclosing_member_indices=(), material_refutations=(), edge_refutations=())
        assessments.append(item)
    work = collection.work
    base_work = replace(work, material_value_visit_bound=work.material_value_visit_bound - stage.value_visits,
                        material_retained_byte_bound=work.material_retained_byte_bound - stage.retained_bytes,
                        retained_byte_bound=work.retained_byte_bound - stage.retained_bytes,
                        peak_temporary_byte_bound=stage.prior_peak_temporary_bytes,
                        started_peak_temporary_byte_bound=stage.prior_started_peak_temporary_bytes)
    return replace(collection, assessments=tuple(assessments), work=base_work,
                   failure_kind=PhotoFrameCrossFailureKind.MEMBER_AUTHORITY_UNAVAILABLE, scoped_texture=None)


def validate_ordinary_scoped_photo_membership(lane, collection, attempt, source_id, extent, *, read_proof):
    stages = () if collection is None else tuple(stage for stage in (
        collection.scoped_texture, collection.scoped_exterior) if stage is not None)
    occupancy = lane.get("native_scoped_occupancy")
    if bool(stages) != (occupancy is not None):
        raise ValueError('scoped Frame measurement changed its original source occupancy owner')
    if not stages:
        return collection
    occupancy = read_proof(occupancy, ContentOccupancyObservationSet)
    if occupancy.lane_id != lane["lane_id"]:
        raise ValueError('scoped Frame measurement borrowed occupied cells from another lane')
    if attempt is not None and attempt.support_connection_evidence is not None:
        registered = {item.query.query_id: item for item in attempt.support_connection_evidence.measurements}
        if any(registered.get(item.query.query_id) != item for stage in stages
               for item in stage.original_short_measurements):
            raise ValueError('scoped Frame measurement changed the original enclosing-support queries')
    before_exterior = separate_scoped_photo_exterior(collection)
    base = separate_original_membership(before_exterior)
    actual = base
    if (texture := collection.scoped_texture) is not None:
        polarity = read_proof(lane["sequence_polarity_views"], SequencePolarityProof)
        if polarity.source is None or polarity.source.normalization_baseline is None:
            raise ValueError('short-edge texture lost the original source sequence registration')
        source = polarity.source
        measurements = (source.normalization_baseline, *source.measurements, *texture.original_short_measurements)
        bands = tuple(read_proof(item, SeparatorBandObservation) for item in lane["separator_bands"])
        actual = replay_scoped_photo_texture(base, texture, measurements, bands, source_id, extent, occupancy)
        if actual != before_exterior:
            raise ValueError('short-edge texture changed the original Frame membership')
    if (exterior := collection.scoped_exterior) is not None:
        actual = replay_scoped_photo_exterior(actual, exterior, exterior.original_short_measurements,
                                               source_id, extent, occupancy)
    if actual != collection or lane["peak_temporary_bytes"] < collection.work.peak_temporary_byte_bound:
        raise ValueError('scoped Frame measurement changed the original members or memory')
    return base


def validate_reused_carrier_support(collection, attempt, source_id, source_extent):
    if attempt is None or attempt.common_output is None:
        return
    stage = attempt.common_output.exterior_cross_stage
    if stage is None:
        return
    if (stage.source_id, stage.source_extent) != (source_id, source_extent):
        raise ValueError("carrier protection borrowed another TIFF")
    verified_scoped_carriers = {}
    for read in stage.reads:
        if isinstance(read.plan, CarrierExteriorPlan) and read.observation is not None:
            validate_carrier_extent(read.observation, read.plan)
        elif isinstance(read, ScopedCarrierExtentRead):
            if (not 1 <= read.frame_ordinal <= len(collection.assessments)
                    or read.anchor_ordinal != read.frame_ordinal and (
                        abs(read.anchor_ordinal - read.frame_ordinal) != 1 or read.anchor_ordinal not in verified_scoped_carriers)):
                raise ValueError('scoped carrier protection left its original Frame position')
            assessment = collection.assessments[read.frame_ordinal - 1]
            axis = int(assessment.registration.scope.domain.width_axis.value == 'y')
            dimensions = ((source_extent.height, source_extent.width) if axis == 0
                          else (source_extent.width, source_extent.height))
            footprint = attempt.common_output.output_footprints[read.frame_ordinal - 1]
            traces = tuple(point[axis] for point in footprint.mandatory_source_footprint)
            neighbor = None if read.anchor_ordinal == read.frame_ordinal else collection.assessments[read.anchor_ordinal - 1]
            prior = None if neighbor is None else verified_scoped_carriers[read.anchor_ordinal]
            expected = scoped_carrier_extent_plan(dimensions, FiniteInterval(min(traces), max(traces)),
                                                   assessment, collection.scoped_exterior, neighbor=neighbor, prior=prior)
            if expected is not None and read.plan.preserve_all_non_exterior:
                expected = replace(expected, preserve_all_non_exterior=True)
            if expected is None or read.plan != expected:
                raise ValueError('scoped carrier protection changed its original photo fronts or width')
            validate_scoped_carrier_extent(read.observation, expected, prior=prior)
            if neighbor is None and read.observation.protected_normal_interval_px is not None:
                verified_scoped_carriers[read.frame_ordinal] = read.observation
    if not stage.reused_carrier_frame_ordinals:
        return
    texture = collection.scoped_texture
    if texture is None:
        raise ValueError("carrier protection reused an unrecorded source read")
    carriers = {item.scope_id: item.carrier for item in texture.attempts if item.carrier is not None}
    common = attempt.common_output
    for ordinal in stage.reused_carrier_frame_ordinals:
        scope = collection.assessments[ordinal - 1].registration.scope
        carrier = carriers.get(scope.scope_id)
        footprint = common.output_footprints[ordinal - 1]
        axis = int(scope.domain.width_axis.value == "y")
        if carrier is None or any(not carrier.plan.protected_trace_interval_px.contains(point[axis])
                                  for point in footprint.mandatory_source_footprint):
            raise ValueError("carrier protection reused an incomplete physical photo range")
