"""Rebuild the signed local front and undo only its recorded Frame refutations."""

from dataclasses import replace

import numpy as np
from scipy.spatial import ConvexHull, QhullError

from x5crop.detection.photo_geometry.native_photo_stock_front import validate_stock_front
from x5crop.detection.photo_geometry.native_stock_front_stage import (
    apply_stock_front_refutations, build_scoped_stock_front,
)
from x5crop.detection.photo_geometry.transition_peak_validation import validate_peak_source_measurements


def validate_scoped_film_reference(donor, source_id, extent, query_id, band_id, windows):
    reference = donor.reference
    if ((donor.source_id, donor.source_extent, donor.query_id, donor.band_id)
            != (source_id, extent, query_id, band_id)
            or reference.radius_px != 0 or len(reference.cores) != len(windows)):
        raise ValueError('scoped film reference borrowed a different original film band')
    for core, window in zip(reference.cores, windows, strict=True):
        if ((core.left_id, core.right_id, core.trace, *core.coordinate_range) != window
                or len(core.transverse_median_rgb) != window[-1] - window[-2]
                or any(len(row) != 3 or any(type(code) is not int or not 0 <= code <= 65535 for code in row)
                       for row in core.transverse_median_rgb)):
            raise ValueError('scoped film reference changed the full original pixels or peaks')
    colors = np.asarray([row for core in reference.cores for row in core.transverse_median_rgb], dtype=float)
    try:
        planes = tuple(tuple(map(float, row)) for row in ConvexHull(colors).equations)
    except (ValueError, QhullError) as error:
        raise ValueError('scoped film reference has no measured color hull') from error
    if planes != reference.planes:
        raise ValueError('scoped film reference changed its measured hull')


class _RecordedStockFront:
    def __init__(self, stage, extent):
        self.source_id = None if stage is None else stage.source_id
        self.attempts = () if stage is None else stage.attempts
        self.extent = extent
        self.donor_index = 0
        self.read_index = 0

    def _finish_attempt(self):
        if self.donor_index and self.read_index != len(self.attempts[self.donor_index - 1].reads):
            raise ValueError('stock-side front retained an unplanned original read')

    def donor(self, scope, query_id, band_id, windows):
        self._finish_attempt()
        if self.donor_index >= len(self.attempts):
            raise ValueError('stock-side front omitted a planned original film reference')
        attempt = self.attempts[self.donor_index]
        self.donor_index += 1
        self.read_index = 0
        if (attempt.scope_id, attempt.donor_query_id, attempt.donor_band_id) != (scope.scope_id, query_id, band_id):
            raise ValueError('stock-side front changed its original film registration')
        if attempt.donor is not None:
            validate_scoped_film_reference(attempt.donor, self.source_id, self.extent, query_id, band_id, windows)
        return attempt.donor

    def front(self, plan, reference):
        attempt = self.attempts[self.donor_index - 1]
        if self.read_index >= len(attempt.reads) or attempt.donor.reference != reference:
            raise ValueError('stock-side front omitted a planned read or changed its film reference')
        read = attempt.reads[self.read_index]
        self.read_index += 1
        validate_stock_front(read, plan)
        return read

    def finish(self):
        self._finish_attempt()
        if self.donor_index != len(self.attempts):
            raise ValueError('stock-side front retained an unplanned film reference')


def replay_scoped_stock_front(collection, stage, measurements, polarity, bands, source_id, extent,
                             occupancy, width_limited_ordinals):
    if stage is not None:
        originals = {item.query.query_id: item for item in measurements}
        if (stage.source_id != source_id or occupancy is None
                or any(not 1 <= ordinal <= len(collection.assessments) for ordinal in width_limited_ordinals)
                or any(originals.get(item.query.query_id) != item or item.query.lane_id != occupancy.lane_id
                       for item in stage.original_short_measurements)):
            raise ValueError('stock-side front changed its original TIFF, ordinals or short-axis measurements')
        validate_peak_source_measurements(stage.original_short_measurements, source_id=source_id, source_extent=extent)
    replay = _RecordedStockFront(stage, extent)
    actual = build_scoped_stock_front(collection, measurements, polarity, bands, source_id,
                                     occupancy, width_limited_ordinals, replay)
    replay.finish()
    if (None if actual is None else actual.scoped_stock_front) != stage:
        raise ValueError('stock-side front changed its original work or rejected edge ledger')
    return actual


def separate_scoped_stock_front(collection):
    stage = collection.scoped_stock_front
    if stage is None:
        return collection
    earlier_assessments = []
    for assessment in collection.assessments:
        scope_id = assessment.registration.scope.scope_id
        suffix = tuple(item for item in stage.edge_refutations if item.scope_id == scope_id)
        if suffix:
            if assessment.edge_refutations[-len(suffix):] != suffix:
                raise ValueError('stock-side front changed an earlier independent refutation')
            assessment = apply_stock_front_refutations(assessment, assessment.edge_refutations[:-len(suffix)])
            if assessment is None:
                raise ValueError('stock-side front borrowed an incomplete original Frame')
        earlier_assessments.append(assessment)
    work = collection.work
    earlier = replace(work, material_value_visit_bound=work.material_value_visit_bound - stage.value_visits,
                      material_retained_byte_bound=work.material_retained_byte_bound - stage.retained_bytes,
                      retained_byte_bound=work.retained_byte_bound - stage.retained_bytes,
                      peak_temporary_byte_bound=stage.prior_peak_temporary_bytes,
                      started_peak_temporary_byte_bound=stage.prior_started_peak_temporary_bytes)
    return replace(collection, assessments=tuple(earlier_assessments), work=earlier, scoped_stock_front=None)
