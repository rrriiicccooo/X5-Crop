from __future__ import annotations

from x5crop.detection.evidence.scan_canvas import CanvasAxisScaleIntervals
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.domain import PositiveInterval
from x5crop.formats import FramePhysicalSpec


_SHARED_FIXTURE_HOLDER_PROFILE_ID = "test_shared_scan_canvas"


def shared_source_geometry(
    frame_spec: FramePhysicalSpec,
    width_scale_px_per_mm: PositiveInterval,
    height_scale_px_per_mm: PositiveInterval,
) -> SourceScanGeometry:
    """Build the legacy tests' one-shared-scale source input explicitly.

    Most pre-declared-scale tests supplied two holder-axis constraints for the
    same physical scan scale.  Preserve that synthetic input by taking their
    intersection, then declaring both photo axes against one fixture holder.
    This helper is intentionally test-only; production code must receive the
    complete declared scan-window authority directly.
    """
    minimum = max(
        width_scale_px_per_mm.minimum,
        height_scale_px_per_mm.minimum,
    )
    maximum = min(
        width_scale_px_per_mm.maximum,
        height_scale_px_per_mm.maximum,
    )
    if maximum < minimum:
        raise ValueError("holder axes do not provide one source scan scale")
    shared_scale = PositiveInterval(minimum, maximum)
    scale_authority = CanvasAxisScaleIntervals(
        holder_profile_id=_SHARED_FIXTURE_HOLDER_PROFILE_ID,
        width_axis_px_per_mm=shared_scale,
        height_axis_px_per_mm=shared_scale,
        scale_height_over_width=PositiveInterval.exact(1.0),
        source_width_axis="x",
        source_height_axis="y",
    )
    return SourceScanGeometry.create(
        frame_spec,
        scale_authority=scale_authority,
    )
