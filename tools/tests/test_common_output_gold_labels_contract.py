"""Composite plans qualify only on their own complete geometry and budgets."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from tools.regression.gold_analysis import (
    RETAINED_PLACEMENT_SCOPE, _retained_placement_gold_labels, _retained_placement_summary,
)
from tools.regression.report_validation import _read_common_proof
from tools.regression.placement_ranking import _examples
from tools.tests.output_fixture_support import _lane, _placement, translated_h
from tools.tests.template_runtime_test_support import retained_proposal_fixture
from tools.tests.test_gold_accuracy_contract import _directional_geometry
from x5crop.detection.photo_geometry.template_common_output import CommonHOutput, materialize_common_h_output
from x5crop.report.read_models import typed_read_model


def _fixture(delta=5):
    first = _placement()
    common = materialize_common_h_output((first, translated_h(first, delta)), ((0, 1), ()),
                                         lane=_lane(), layout="horizontal")
    if common.failure is not None:
        raise AssertionError(common.failure)
    common_record = typed_read_model(common)
    # Synthetic picture coordinates independent of the padded proposal.
    polygon = [[0., 20.], [360., 20.], [360., 250.], [0., 250.]]
    gold = {"sample_id": "common-plan", "count": 1, "format_id": "120-66",
            "confirmed_geometry": _directional_geometry(deepcopy(polygon))}
    lane = {"placement_proposal": typed_read_model(retained_proposal_fixture("native", generated=False)),
            "alternative_placement_proposals": [], "conditional_proposal_placement_id": None,
            "independent_phase_review": None, "common_h_output": common_record,
            "source_native_size_review": None, "fixed_window_center_review": None}
    return gold, lane


def _analysis(labels):
    return {"sample_id": "common-plan", "source_sha256": "a" * 64, "cohort_role": "nominal", "count": 1,
            "retained_placement_scope": RETAINED_PLACEMENT_SCOPE, "retained_placement_gold_labels": labels,
            "decision_status": "needs_review", "placement_failure_gap": "direct_use_budget_exhausted",
            "phase_failure_kind": None, "cross_failure_kind": None}


class CommonOutputGoldLabelsContractTest(unittest.TestCase):
    def test_original_member_window_cannot_cover_a_cut_in_the_delivered_photo(self):
        gold, lane = _fixture()
        original = lane["common_h_output"]["output_footprints"][0]["required_source_footprint"]
        gold["confirmed_geometry"] = _directional_geometry(deepcopy(original))
        label = _retained_placement_gold_labels(gold, lane)[-1]
        self.assertEqual(label["budget_state"], "passed")
        self.assertEqual(label["geometry_conformance"], "unsafe")
        self.assertTrue(label["frame_diagnostics"][0]["inward_failure_sides"])

    def test_complete_common_window_has_its_own_safe_budget_label(self):
        gold, lane = _fixture()
        labels = _retained_placement_gold_labels(gold, lane)
        self.assertEqual([item["role"] for item in labels], ["primary", "common_output"])
        self.assertEqual(labels[0]["geometry_conformance"], "not_available")
        self.assertEqual(labels[1]["geometry_conformance"], "safe")
        self.assertEqual(labels[1]["budget_state"], "passed")
        self.assertIsNone(labels[1]["acceptability_features"])
        summary = _retained_placement_summary((_analysis(labels),))
        self.assertEqual(summary["safe_and_budget_passed"]["task_ids"], ["common-plan"])
        self.assertEqual(summary["placement_label_counts"], {"not_available": 1, "safe": 1})

    def test_safe_geometry_cannot_borrow_a_native_budget_or_approval(self):
        gold, lane = _fixture(delta=30)
        labels = _retained_placement_gold_labels(gold, lane)
        self.assertEqual(labels[-1]["geometry_conformance"], "safe")
        self.assertEqual(labels[-1]["budget_state"], "failed")
        summary = _retained_placement_summary((_analysis(labels),))
        self.assertEqual(summary["at_least_one_safe_task_count"], 1)
        self.assertEqual(summary["safe_and_budget_passed"]["task_count"], 0)
        gold["confirmed_geometry"]["frames"][0]["polygon_source_pixel_center_coordinates"][0][0] -= 1000
        unsafe = _retained_placement_gold_labels(gold, lane)
        self.assertEqual(unsafe[-1]["geometry_conformance"], "unsafe")

    def test_complete_phase_selection_consumes_the_composite_label(self):
        gold, lane = _fixture()
        selected = _read_common_proof(lane.pop("common_h_output"), CommonHOutput)
        lane["common_h_output"] = None
        lane["common_phase_selection"] = {"placement_id": selected.placement_id}
        with patch("tools.regression.phase_output_validation.read_common_phase_selection", return_value=selected):
            labels = _retained_placement_gold_labels(gold, lane)
        self.assertEqual([item["role"] for item in labels], ["primary", "common_output"])
        self.assertEqual(labels[-1]["placement_id"], selected.placement_id)
        self.assertEqual(labels[-1]["geometry_conformance"], "safe")
        self.assertEqual(labels[-1]["budget_state"], "passed")
        self.assertIsNone(labels[-1]["acceptability_features"])

    def test_common_proof_never_masquerades_as_one_ranked_native_placement(self):
        gold, lane = _fixture()
        labels = _retained_placement_gold_labels(gold, lane)
        self.assertEqual(_examples((_analysis(labels),)), ())
        borrowed = deepcopy(labels)
        borrowed[-1]["acceptability_features"] = borrowed[0]["acceptability_features"]
        with self.assertRaisesRegex(ValueError, "borrow"):
            _retained_placement_summary((_analysis(borrowed),))
        with self.assertRaisesRegex(ValueError, "borrow"):
            _examples((_analysis(borrowed),))

    def test_duplicate_or_misordered_composite_labels_are_rejected(self):
        gold, lane = _fixture()
        labels = _retained_placement_gold_labels(gold, lane)
        duplicate = deepcopy(labels[-1])
        duplicate["placement_id"] += ":duplicate"
        for invalid in ((labels[-1], labels[0]), (*labels, duplicate)):
            with self.subTest(roles=[item["role"] for item in invalid]):
                with self.assertRaisesRegex(ValueError, "identities"):
                    _retained_placement_summary((_analysis(list(invalid)),))


if __name__ == "__main__":
    unittest.main()
