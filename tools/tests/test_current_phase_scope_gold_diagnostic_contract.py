"""Current-scope gold labels cannot select favorable history or grant authority."""

from copy import deepcopy
import unittest

from tools.regression.gold_analysis import _current_phase_scope_gold_diagnostic
from tools.tests.output_fixture_support import _placement, native_output, translated_h
from tools.tests.test_gold_accuracy_contract import _directional_geometry
from x5crop.detection.photo_geometry.template_output import common_phase_output_footprint
from x5crop.report.read_models import typed_read_model


def _fixture(delta=5):
    first = _placement()
    placements = (first, translated_h(first, delta))
    common = common_phase_output_footprint(placements, tuple(native_output(p) for p in placements))
    window = typed_read_model(common)
    picture = [[0., 20.], [360., 20.], [360., 250.], [0., 250.]]
    gold = {"sample_id": "current-scope", "count": 1, "format_id": "120-66",
            "confirmed_geometry": _directional_geometry(picture)}
    scoped = {"scope_id": "current", "state": "supported", "common_outputs": [window],
              "common_failure": None}
    historical = {"scope_id": "historical", "state": "supported", "common_outputs": [deepcopy(window)],
                  "common_failure": None}
    lane = {"phase_competition": {"current_competition_scope_id": "current",
            "competition_scopes": [{"scope_id": "historical", "members": [0, 1, 2]},
                                   {"scope_id": "current", "members": [0, 1]}]},
            "complete_phase_output": {"scope_outputs": [historical, scoped]}}
    return gold, lane


class CurrentPhaseScopeGoldDiagnosticContractTest(unittest.TestCase):
    def test_exact_pointer_survives_reordered_scopes_and_keeps_diagnostic_role(self):
        gold, lane = _fixture()
        expected = _current_phase_scope_gold_diagnostic(gold, lane)
        self.assertTrue(expected["diagnostic_only"])
        self.assertEqual(expected["scope_id"], "current")
        self.assertEqual(expected["member_count"], 2)
        self.assertEqual(expected["geometry_conformance"], "safe")
        self.assertEqual(expected["budget_state"], "passed")
        lane["phase_competition"]["competition_scopes"].reverse()
        lane["complete_phase_output"]["scope_outputs"].reverse()
        self.assertEqual(_current_phase_scope_gold_diagnostic(gold, lane), expected)

    def test_missing_pointer_or_unrequested_proof_does_not_borrow_history(self):
        gold, lane = _fixture()
        lane["phase_competition"]["current_competition_scope_id"] = None
        self.assertIsNone(_current_phase_scope_gold_diagnostic(gold, lane))
        lane["phase_competition"]["current_competition_scope_id"] = "current"
        lane["complete_phase_output"] = None
        self.assertIsNone(_current_phase_scope_gold_diagnostic(gold, lane))

    def test_unavailable_current_scope_does_not_select_supported_history(self):
        gold, lane = _fixture()
        current = lane["complete_phase_output"]["scope_outputs"][1]
        current.update(common_outputs=[], state="unavailable", common_failure="missing member qualification")
        result = _current_phase_scope_gold_diagnostic(gold, lane)
        self.assertEqual(result["scope_id"], "current")
        self.assertEqual(result["geometry_conformance"], "not_available")
        self.assertEqual(result["budget_state"], "not_evaluated")

    def test_scope_identity_must_be_unique_and_retained(self):
        gold, lane = _fixture()
        for scopes, outputs in ((lane["phase_competition"]["competition_scopes"][:1],
                                lane["complete_phase_output"]["scope_outputs"]),
                               (lane["phase_competition"]["competition_scopes"],
                                lane["complete_phase_output"]["scope_outputs"] * 2)):
            malformed = deepcopy(lane)
            malformed["phase_competition"]["competition_scopes"] = scopes
            malformed["complete_phase_output"]["scope_outputs"] = outputs
            with self.assertRaisesRegex(ValueError, "exact unique producer scope"):
                _current_phase_scope_gold_diagnostic(gold, malformed)

    def test_empty_current_producer_keeps_its_identity_without_borrowing_history(self):
        gold, lane = _fixture()
        lane["phase_competition"]["competition_scopes"][1]["members"] = []
        lane["complete_phase_output"]["scope_outputs"].pop()
        result = _current_phase_scope_gold_diagnostic(gold, lane)
        self.assertEqual(result["scope_id"], "current")
        self.assertEqual(result["member_count"], 0)
        self.assertEqual(result["geometry_conformance"], "not_available")
        self.assertEqual(result["budget_state"], "not_evaluated")

    def test_budget_failure_keeps_own_geometry_and_never_borrows_native_budget(self):
        gold, lane = _fixture(delta=35)
        result = _current_phase_scope_gold_diagnostic(gold, lane)
        self.assertEqual(result["geometry_conformance"], "safe")
        self.assertEqual(result["budget_state"], "failed")
        self.assertEqual(len(result["window_budgets"][0]["member_placement_ids"]), 2)
        gold["confirmed_geometry"]["frames"][0]["polygon_source_pixel_center_coordinates"][0][0] -= 1000
        unsafe = _current_phase_scope_gold_diagnostic(gold, lane)
        self.assertEqual(unsafe["geometry_conformance"], "unsafe")
        self.assertEqual(unsafe["budget_state"], "failed")


if __name__ == "__main__":
    unittest.main()
