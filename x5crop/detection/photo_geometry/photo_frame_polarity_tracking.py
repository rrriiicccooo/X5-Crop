"""Additional coherent raw tracks inside an already owned photo domain.

The mixed tracker remains authoritative input.  A signed view can add a
complete strong line; it cannot drop a raw peak or authorize a photo domain.
"""

from dataclasses import replace
import math

from .line_observations import TransitionRegionMeasurementBasis
from .measurement_model import transition_background_preference_side
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, QueryPurpose, SPATIAL_SUPPORT_REGION_COUNT
from .physical_identity import physical_observation_id
from .robust_line_fit import physical_line_region
from .trace_support import source_spanning_continuous_trace_support, trace_support_is_one_connected_run
from .transition_tracking import _track_transition_regions


def photo_frame_tracking_work_bound(point_count, trace_count):
    """Mixed plus two signed passes, filtering and complete physical clipping."""
    # Reciprocal-nearest distance lists may need comparison sorting. Across
    # the mixed and disjoint signed inputs, their total pair count is at most
    # 2 P**2; do not price this as a linear or merely quadratic scan.
    # A k-point track emits at most 4k maximal intervals. With k <= T and
    # sum(k) <= P per partition, all added physical clipping is O(P T**2).
    from .native_photo_peak_association import native_photo_peak_association_work_bound
    return (3 * (point_count * point_count + point_count * trace_count)
            + 256 * point_count * point_count * max(1, point_count.bit_length())
            + 512 * point_count * (trace_count + 1) ** 2
            + 512 * (point_count + trace_count + 1) * max(1, point_count.bit_length())
            + native_photo_peak_association_work_bound(point_count, trace_count))


def photo_frame_tracking_storage_bound(point_count, trace_count):
    """Original views, signed candidates and their shared raw references."""
    from .native_photo_peak_association import native_photo_peak_association_storage_bound
    return (65536 + 12288 * point_count + 384 * point_count * trace_count + 1536 * trace_count
            + native_photo_peak_association_storage_bound(point_count, trace_count))


def photo_frame_tracking_preflight_bytes(raw_counts, trace_counts):
    """Keep every completed profile beside the next frame's tracking scratch."""
    return sum(65536 + 128 * raw + 128 * traces
               + photo_frame_tracking_storage_bound(raw, traces)
               for raw, traces in zip(raw_counts, trace_counts, strict=True))


def add_photo_frame_polarity_regions(view, original_regions, *, reference_trace_px):
    """Retain mixed regions and add only complete, strong signed raw lines."""
    from .template_photo_frame_measurement import PhotoFrameMeasurementView
    if not isinstance(view, PhotoFrameMeasurementView) or not isinstance(original_regions, tuple):
        raise TypeError('photo polarity tracking requires its complete original scoped view')
    required_side = (-1 if view.query.purpose == QueryPurpose.TOP_CORRIDOR else
                     1 if view.query.purpose == QueryPurpose.BOTTOM_CORRIDOR else None)
    if required_side is None:
        raise ValueError('photo polarity tracking requires an original top/bottom view')
    represented = {frozenset(region.transition_ids) for region in original_regions}
    raw = {point.transition_id: point for point in view.transitions}
    additions = []
    for polarity in (-1, 1):
        regions = _track_transition_regions((view,), reference_trace_px=reference_trace_px,
            boundary_axis_scale_px_per_mm=view.query.boundary_axis_scale_px_per_mm,
            minimum_independent_support_regions=1,
            measurement_basis=TransitionRegionMeasurementBasis.DIRECT_TRACE,
            _direct_polarity=polarity)
        for region in regions:
            identities = frozenset(region.transition_ids)
            if identities in represented or region.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT:
                continue
            points = tuple(raw[identity] for identity in region.transition_ids)
            if any(point.gradient_z < SPEC.gradient_z_minimum or
                   max(point.tone_z, point.texture_z) < SPEC.tone_or_texture_z_minimum for point in points):
                continue
            traces = tuple(sorted(point.trace_coordinate_px for point in points))
            if (not trace_support_is_one_connected_run(view.query.trace_positions_px, traces, spec=SPEC)
                    or not source_spanning_continuous_trace_support(view.query.trace_positions_px, traces, spec=SPEC)
                    or 2 * sum(transition_background_preference_side(point) == required_side
                               for point in points) <= len(points)):
                continue
            physical = physical_line_region(tuple((float(point.trace_coordinate_px),
                point.physical_position_interval_px) for point in points),
                math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)), reference_trace_px)
            if physical is None:
                continue
            identity = physical_observation_id('photo-frame-polarity-region', view.query.purpose.value,
                                               polarity, *(str(value) for value in region.transition_ids))
            additions.append(replace(region, region_id=str(identity)))
            represented.add(identities)
        # Rejected regions from one sign must not remain live while the next
        # full tracker call constructs its candidate tuple.
        del regions
    return (*original_regions, *additions) if additions else original_regions
