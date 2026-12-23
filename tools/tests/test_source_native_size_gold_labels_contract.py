"""The one measured-size Review label keeps its own geometry and slot budgets."""

from copy import deepcopy
from dataclasses import replace
from functools import lru_cache

from x5crop.detection.photo_geometry.direct_composition import compose_source
import unittest
from unittest.mock import patch

from tools.regression.gold_analysis import (
    RETAINED_PLACEMENT_SCOPE, _retained_placement_gold_labels, _retained_placement_summary,
)
from tools.regression.placement_ranking import _examples
from tools.tests.template_runtime_test_support import retained_proposal_fixture
from tools.tests.test_gold_accuracy_contract import _directional_geometry
from tools.tests.test_photo_frame_output_replay_contract import _fixture, _produce
from x5crop.domain import FiniteInterval
from x5crop.detection.gate_checks import GateGap, failure_fact
from x5crop.detection.photo_geometry.source_native_size_review import (
    SourceNativeSizeFailure, SourceNativeSizePlan, SourceNativeSizeReview, SourceNativeSizeWork,
)
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.template_output import (
    common_direct_use_budget_assessment, common_h_output_footprint,
    output_footprint_from_template_placement,
)
from x5crop.detection.photo_geometry.template_photo_frame_output_size import (
    NativeSourceOutputSizeAssessment, NativeSourceSizeFailure, native_source_output_size_assessment,
)
from x5crop.detection.photo_geometry.template_placement import compose_format_placement
from x5crop.report.read_models import typed_read_model
from x5crop.detection.photo_geometry.template_retained_proposal_capacity import (
    MAX_RETAINED_SOURCE_PROPOSALS, source_size_retention_visit_bound,
)


@lru_cache(maxsize=2)
def _source_review(*, expanded_parent=False):
    """Use independent typed measurements and preserve the original parent envelope."""
    case = _fixture()
    batch, _attempt = _produce(case)
    parent = case.outer
    if expanded_parent:
        bindings = tuple(replace(
            binding,
            coordinate_interval_px=FiniteInterval(
                binding.full_interval_px.minimum - 10.0, binding.full_interval_px.maximum + 10.0,
            ),
            full_interval_px=FiniteInterval(
                binding.full_interval_px.minimum - 10.0, binding.full_interval_px.maximum + 10.0,
            ),
            physical_line_region=None,
        ) for binding in parent.cross_fit.direct_bindings)
        cross = replace(parent.cross_fit, direct_bindings=bindings,
                        top_full_interval_px=bindings[0].full_interval_px,
                        bottom_full_interval_px=bindings[1].full_interval_px)
        parent = compose_format_placement(
            lane_id=parent.lane_id, frame_spec=parent.frame_spec,
            source_scan_geometry=parent.source_scan_geometry, sequence_fit=parent.sequence_fit,
            global_lattice_authority=None, cross_fit=cross,
            width_axis=parent.width_axis, height_axis=parent.height_axis,
            width_authority_px=parent.width_authority_px, height_authority_px=parent.height_authority_px,
        )
    assessment = native_source_output_size_assessment(case.source, batch, parent, source_output_count=3)
    if assessment.proof is None:
        raise AssertionError(assessment.failure)
    projection = project_format_placement(parent)
    outputs = tuple(common_h_output_footprint(
        (parent,), (output_footprint_from_template_placement(
            parent, projection, lane=case.prepared.lane, lane_ordinal=ordinal, layout="horizontal",
        ),), native_photo_output_size_proof=assessment.proof,
    ) for ordinal in range(1, 4))
    plan = SourceNativeSizePlan(3, 10_000_000, 1_000_000, 1_000_000, 0, 20_000_000, 0, 2_000_000)
    return SourceNativeSizeReview(
        "source-native-size-review:expanded" if expanded_parent else "source-native-size-review:complete",
        parent, assessment, outputs, None, None,
        SourceNativeSizeWork(plan, True, len(assessment.donors), len(outputs)),
    )


def _gold_fixture(review):
    outputs = typed_read_model(compose_source(_source_review().output_footprints).windows)
    geometry = _directional_geometry(deepcopy(outputs[0]["required_source_footprint"]))
    first_frame = geometry["frames"][0]
    geometry["count"] = len(outputs)
    geometry["frames"] = [
        {**deepcopy(first_frame), "frame_index": ordinal,
         "polygon_source_pixel_center_coordinates": deepcopy(output["required_source_footprint"])}
        for ordinal, output in enumerate(outputs, 1)
    ]
    geometry["boundary_pool"] = []
    geometry["slots"] = []
    for ordinal, output in enumerate(outputs, 1):
        polygon = output["required_source_footprint"]
        start_id, end_id = f"B{2 * ordinal - 1:03d}", f"B{2 * ordinal:03d}"
        geometry["boundary_pool"].extend((
            {"line_id": start_id, "review_basis": "directly_visible", "points_raw": [polygon[0], polygon[3]]},
            {"line_id": end_id, "review_basis": "directly_visible", "points_raw": [polygon[1], polygon[2]]},
        ))
        geometry["slots"].append({"ordinal": ordinal, "slot_kind": "image", "reference_geometry": {
            "kind": "boundary_pair", "start_boundary_id": start_id, "end_boundary_id": end_id,
        }})
    geometry["coordinate_system"]["canonical_extent"] = outputs[0]["source_extent"]
    gold = {"sample_id": "source-size-review", "count": 3, "format_id": "120-66",
            "confirmed_geometry": geometry}
    lane = {"placement_proposal": typed_read_model(retained_proposal_fixture("native", generated=False)),
            "alternative_placement_proposals": [], "conditional_proposal_placement_id": None,
            "independent_phase_review": None, "common_h_output": None,
            "source_native_size_review": typed_read_model(review), "fixed_window_center_review": None}
    return gold, lane


def _analysis(labels):
    return {"sample_id": "source-size-review", "source_sha256": "a" * 64, "cohort_role": "nominal",
            "count": 3, "retained_placement_scope": RETAINED_PLACEMENT_SCOPE,
            "retained_placement_gold_labels": labels, "decision_status": "needs_review",
            "placement_failure_gap": "direct_use_budget_exhausted", "phase_failure_kind": None,
            "cross_failure_kind": None}


class SourceNativeSizeGoldLabelsContractTest(unittest.TestCase):
    def test_complete_review_has_its_own_label_and_every_slot_budget(self):
        review = _source_review()
        gold, lane = _gold_fixture(review)
        with patch("x5crop.detection.photo_geometry.template_output.common_direct_use_budget_assessment",
                   wraps=common_direct_use_budget_assessment) as budget:
            labels = _retained_placement_gold_labels(gold, lane)
        self.assertEqual(budget.call_count, 3)
        self.assertEqual([item["role"] for item in labels], ["primary", "source_size_review"])
        self.assertEqual(labels[-1]["geometry_conformance"], "safe")
        self.assertEqual(labels[-1]["budget_state"], "passed")
        self.assertEqual(labels[-1]["output_footprints"], typed_read_model(compose_source(review.output_footprints).windows))
        self.assertIsNone(labels[-1]["acceptability_features"])
        self.assertEqual(_examples((_analysis(labels),)), ())
        summary = _retained_placement_summary((_analysis(labels),))
        self.assertEqual(summary["safe_and_budget_passed"]["task_ids"], ["source-size-review"])

    def test_budget_failure_keeps_generated_geometry_and_cannot_borrow_approval(self):
        gold, lane = _gold_fixture(_source_review(expanded_parent=True))
        labels = _retained_placement_gold_labels(gold, lane)
        self.assertEqual(labels[-1]["generation_state"], "generated")
        self.assertIsNone(labels[-1]["generation_failure"])
        self.assertEqual(labels[-1]["geometry_conformance"], "safe")
        self.assertEqual(labels[-1]["budget_state"], "failed")
        analysis = _analysis(labels)
        analysis["decision_status"] = "approved_auto"
        summary = _retained_placement_summary((analysis,))
        self.assertEqual(summary["safe_and_budget_passed"]["task_count"], 0)

    def test_complete_geometry_requires_the_same_full_task_budget_count(self):
        gold, lane = _gold_fixture(_source_review())
        labels = _retained_placement_gold_labels({**gold, "count": 4}, lane)
        self.assertEqual(labels[-1]["budget_state"], "incomplete")

    def test_generation_failure_keeps_independent_donors_and_typed_failure(self):
        review = _source_review()
        donors = review.size_assessment.donors[:1]
        assessment = NativeSourceOutputSizeAssessment(
            review.parent_placement.placement_id, donors, None,
            NativeSourceSizeFailure.INDEPENDENT_DONORS_UNAVAILABLE, None,
        )
        failure = failure_fact(GateGap.SOURCE_SCAN_GEOMETRY_UNAVAILABLE)
        failed = replace(review, size_assessment=assessment, output_footprints=(),
                         failure_kind=SourceNativeSizeFailure.INDEPENDENT_SIZE_UNAVAILABLE,
                         failure=failure, work=SourceNativeSizeWork(review.work.plan, True, 1, 0))
        gold, lane = _gold_fixture(failed)
        labels = _retained_placement_gold_labels(gold, lane)
        self.assertEqual(lane["source_native_size_review"]["size_assessment"]["donors"], typed_read_model(donors))
        self.assertEqual(labels[-1]["generation_state"], "unavailable")
        self.assertEqual(labels[-1]["generation_failure"], typed_read_model(failure))
        self.assertEqual(labels[-1]["geometry_conformance"], "not_available")
        self.assertEqual(labels[-1]["budget_state"], "not_evaluated")

    def test_common_and_source_size_review_keep_separate_complete_labels(self):
        gold, lane = _gold_fixture(_source_review())
        _,attempt = _produce(_fixture())
        lane["common_h_output"] = typed_read_model(attempt.common_output)
        labels = _retained_placement_gold_labels(gold,lane)
        self.assertEqual([item['role'] for item in labels],
                         ['primary','source_size_review','common_output'])
        self.assertEqual(labels[1]['output_footprints'], typed_read_model(compose_source(_source_review().output_footprints).windows))
        self.assertEqual(labels[2]['output_footprints'], typed_read_model(attempt.common_output.composition.windows))
        self.assertEqual(_examples((_analysis(labels),)),())
        _retained_placement_summary((_analysis(labels),))
        borrowed=deepcopy(labels)
        borrowed[1]['acceptability_features']=borrowed[0]['acceptability_features']
        with self.assertRaisesRegex(ValueError,'borrow'):
            _retained_placement_summary((_analysis(borrowed),))
        with self.assertRaisesRegex(ValueError,'borrow'):
            _examples((_analysis(borrowed),))

    def test_refused_position_keeps_bound_diagnostic_without_an_extra_label(self):
        review=_source_review()
        plan=replace(review.work.plan,prior_retained_proposal_count=MAX_RETAINED_SOURCE_PROPOSALS,
                     retention_visit_bound=source_size_retention_visit_bound(MAX_RETAINED_SOURCE_PROPOSALS))
        refused=replace(review,size_assessment=None,output_footprints=(),
            failure_kind=SourceNativeSizeFailure.BOUND_EXCEEDED,
            failure=failure_fact(GateGap.PRODUCER_BOUND_EXCEEDED),
            work=SourceNativeSizeWork(plan,False,0,0))
        gold,lane=_gold_fixture(refused)
        labels=_retained_placement_gold_labels(gold,lane)
        self.assertEqual([item['role'] for item in labels],['primary'])
        self.assertGreater(lane['source_native_size_review']['work']['charged_value_visit_bound'],0)

    def test_gold_total_bound_preserves_the_original_last_position_and_rejects_a_36th(self):
        gold,lane=_gold_fixture(_source_review())
        lane['alternative_placement_proposals']=[typed_read_model(retained_proposal_fixture(
            identity,generated=False)) for identity in ('runner','cross-runner','conditional')]
        lane['cross_runner_proposal_placement_id']='cross-runner'
        lane['conditional_proposal_placement_id']='conditional'
        kinds=(('native_endpoint',12),('source_clipped_terminal',6),('intrinsic_refit',12))
        lane['independent_phase_review']={'scope':'review_only','reviews':[
            {'kind':kind,'cross_choice':'best','proposal':typed_read_model(retained_proposal_fixture(
                f'{kind}:{i}',generated=False))} for kind,count in kinds for i in range(count)]}
        labels=_retained_placement_gold_labels(gold,lane)
        self.assertEqual(len(labels),MAX_RETAINED_SOURCE_PROPOSALS)
        _retained_placement_summary((_analysis(labels),))
        _,attempt=_produce(_fixture())
        lane['common_h_output']=typed_read_model(attempt.common_output)
        excessive=_retained_placement_gold_labels(gold,lane)
        with self.assertRaisesRegex(ValueError,'identities'):
            _retained_placement_summary((_analysis(excessive),))

    def test_review_scope_is_fixed(self):
        gold,lane=_gold_fixture(_source_review())
        lane["source_native_size_review"]["scope"] = "automatic_output"
        with self.assertRaisesRegex(ValueError, "derived field"):
            _retained_placement_gold_labels(gold, lane)


if __name__ == "__main__":
    unittest.main()
