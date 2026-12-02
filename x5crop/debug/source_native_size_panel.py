"""Independent measured-size Review overlay for the source-axis panel."""

from __future__ import annotations

from PIL import ImageDraw

from ..configuration.diagnostics import DebugStyleParameters
from ..detection.final.model import FinalDetection
from .panel_facts import (
    source_native_size_review_facts,
    source_native_size_review_footprints,
)
from .panel_layout import (
    Viewport, clip_segment_to_box, draw_dashed_polyline, draw_label_chip,
)


def draw_source_native_size_review(
    draw: ImageDraw.ImageDraw,
    detection: FinalDetection,
    selected_viewport: Viewport,
    style: DebugStyleParameters,
    *,
    phase_review_present: bool,
) -> None:
    reviews = source_native_size_review_facts(detection)
    if not reviews:
        return
    for _ordinal, output in source_native_size_review_footprints(detection):
        polygon = selected_viewport.polygon(output.requested_source_footprint)
        for start, end in zip(polygon, polygon[1:] + polygon[:1], strict=True):
            clipped = clip_segment_to_box(start, end, selected_viewport.target_box)
            if clipped is not None:
                draw_dashed_polyline(
                    draw, clipped, style.review_color, style.frame_line_width,
                    style.line_dash_length, style.line_dash_gap, closed=False,
                )
    left, top, _right, _bottom = selected_viewport.target_box
    label_top = top + 8 + (26 if phase_review_present else 0)
    draw_label_chip(
        draw, (left + 8, label_top),
        "MEASURED SIZE REVIEW · MANUAL CHECK REQUIRED",
        style.review_color, style, filled=False,
    )
    failures = tuple(sorted({
        review.failure_kind.value.upper().replace("_", " ")
        for review in reviews if review.failure_kind is not None
    }))
    if failures:
        draw_label_chip(
            draw, (left + 8, label_top + 26),
            "SIZE REVIEW · " + " / ".join(failures),
            style.review_color, style, filled=False,
        )
