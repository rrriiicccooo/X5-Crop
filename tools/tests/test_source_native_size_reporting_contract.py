"""Measured-size Review stays a separate, lossless report and Debug fact."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from tools.tests.test_debug_analysis_contract import _fixture
from tools.tests.test_source_native_size_gold_labels_contract import _source_review
from x5crop.debug.panel_facts import (
    output_footprints,
    source_native_size_review_facts,
    source_native_size_review_footprints,
)
from x5crop.debug.panel_layout import Projection, viewport
from x5crop.debug.source_native_size_panel import draw_source_native_size_review
from x5crop.detection.gate_checks import GateGap, failure_fact
from x5crop.detection.photo_geometry.source_native_size_review import (
    SourceNativeSizeFailure,
    SourceNativeSizePlan,
    SourceNativeSizeReview,
    SourceNativeSizeWork,
)
from x5crop.report.development import development_report_facts
from x5crop.report.read_models import typed_read_model
from x5crop.report.summary import _photo_geometry_facts, photo_geometry_summary


class _ReadView:
    def __init__(self, original, **fields):
        self._original = original
        vars(self).update(fields)

    def __getattr__(self, name):
        return getattr(self._original, name)


@dataclass(frozen=True)
class _UnclosedCollection:
    complete: bool = False
    assessments: tuple[str, ...] = ("retained member", "unresolved member")
    failure_kind: str = "members_unclosed"
    registration_checkpoint: object = None
    scoped_texture: None = None
    scoped_exterior: None = None
    scoped_stock_front: None = None


def _with_review(detection, review, *, collection=None):
    lane, = detection.candidate.geometry.lane_reconstructions
    fields = {"source_native_size_review": review}
    if collection is not None:
        fields["photo_frame_cross"] = collection
    geometry = _ReadView(
        detection.candidate.geometry,
        lane_reconstructions=(_ReadView(lane, **fields),),
    )
    return _ReadView(detection, candidate=_ReadView(detection.candidate, geometry=geometry))


def _failed_review(detection):
    lane, = detection.candidate.geometry.lane_reconstructions
    parent = lane.placement_competition.placements[0]
    plan = SourceNativeSizePlan(parent.output_slot_count, 1, 1, 1, 0, 0, 0, 0)
    return SourceNativeSizeReview(
        "source-native-size-review:bounded", parent, None, (),
        SourceNativeSizeFailure.BOUND_EXCEEDED,
        failure_fact(GateGap.PRODUCER_BOUND_EXCEEDED),
        SourceNativeSizeWork(plan, False, 0, 0),
    )


class SourceNativeSizeReportingContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as temporary:
            cls.configuration, _profile, cls.workspace, cls.detection = _fixture(Path(temporary))

    def test_normal_and_development_reports_always_preserve_the_same_optional_field(self):
        review = _failed_review(self.detection)
        for value in (None, review, _source_review()):
            with self.subTest(review=None if value is None else value.placement_id):
                detection = _with_review(self.detection, value, collection=_UnclosedCollection())
                raw = _photo_geometry_facts(detection)["lanes"][0]
                ordinary = photo_geometry_summary(detection)["lanes"][0]
                development = development_report_facts(detection, self.workspace)["lanes"][0]
                self.assertIs(raw["source_native_size_review"], value)
                self.assertEqual(ordinary["source_native_size_review"], typed_read_model(value))
                self.assertEqual(development["source_native_size_review"], ordinary["source_native_size_review"])
                self.assertEqual(ordinary["photo_frame_cross_attempt"], typed_read_model(_UnclosedCollection()))
                self.assertEqual(development["photo_frame_cross_attempt"], ordinary["photo_frame_cross_attempt"])
                self.assertIsNone(ordinary["common_h_output"])
                self.assertIsNone(development["common_h_output"])

    def test_debug_review_facts_never_enter_final_output(self):
        review = _failed_review(self.detection)
        detection = _with_review(self.detection, review)
        self.assertEqual(source_native_size_review_facts(detection), (review,))
        self.assertEqual(source_native_size_review_footprints(detection), ())
        self.assertIs(output_footprints(detection), self.detection.output_footprints)
        self.assertEqual(source_native_size_review_facts(_with_review(self.detection, None)), ())

    def test_failed_review_overlay_names_manual_check_and_preserves_phase_label_space(self):
        detection = _with_review(self.detection, _failed_review(self.detection))
        style = self.configuration.diagnostics.style
        image = Image.new("RGB", (1000, 250), style.panel_background)
        draw = ImageDraw.Draw(image)
        selected_viewport = viewport(Projection(720, 100, False), (20, 20, 980, 200))
        with patch("x5crop.debug.source_native_size_panel.draw_label_chip") as label:
            draw_source_native_size_review(
                draw, detection, selected_viewport, style, phase_review_present=True,
            )
        self.assertEqual(label.call_args_list[0].args[1], (28, 54))
        self.assertIn("MEASURED SIZE REVIEW", label.call_args_list[0].args[2])
        self.assertIn("MANUAL CHECK", label.call_args_list[0].args[2])
        self.assertIn("BOUND EXCEEDED", label.call_args_list[1].args[2])
        self.assertTrue(all(call.args[3] == style.review_color for call in label.call_args_list))

    def test_review_windows_have_independent_ordinals_and_clipped_dashed_lines(self):
        review = _source_review()
        selected_outputs = (object(),)
        detection = SimpleNamespace(
            candidate=SimpleNamespace(geometry=SimpleNamespace(lane_reconstructions=(
                SimpleNamespace(source_native_size_review=review),
            ))),
            output_slot_identities=tuple(SimpleNamespace(
                lane_id=review.lane_id, lane_ordinal=ordinal, global_output_ordinal=ordinal + 6,
            ) for ordinal in range(1, 4)),
            output_footprints=selected_outputs,
        )
        values = source_native_size_review_footprints(detection)
        self.assertEqual(tuple(ordinal for ordinal, _output in values), (7, 8, 9))
        self.assertEqual(tuple(output for _ordinal, output in values), review.output_footprints)
        self.assertIs(output_footprints(detection), selected_outputs)
        style = self.configuration.diagnostics.style
        image = Image.new("RGB", (1000, 650), style.panel_background)
        draw = ImageDraw.Draw(image)
        selected_viewport = viewport(Projection(500, 300, False), (20, 20, 980, 600))
        with patch("x5crop.debug.source_native_size_panel.draw_dashed_polyline") as line:
            draw_source_native_size_review(draw, detection, selected_viewport, style, phase_review_present=False)
        self.assertEqual(line.call_count, 12)
        for call in line.call_args_list:
            self.assertEqual(call.args[2], style.review_color)
            for x, y in call.args[1]:
                self.assertTrue(20 <= x <= 980)
                self.assertTrue(20 <= y <= 600)


if __name__ == "__main__":
    unittest.main()
