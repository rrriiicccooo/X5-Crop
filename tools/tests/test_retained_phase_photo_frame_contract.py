"""A retained interpretation may measure complete Review proposals only."""

from dataclasses import replace
import unittest

from tools.regression.report_validation import _read_common_proof
from tools.tests.test_photo_frame_cross_collection_contract import _build_inputs, _build_collection
from tools.tests.test_photo_frame_output_replay_contract import _fixture, _produce, _validate
from x5crop.domain import EvidenceState
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossCollection, PhotoFrameInterpretationScope,
)
from x5crop.detection.photo_geometry.template_photo_frame_output import build_photo_frame_common_output
from x5crop.detection.photo_geometry.template_runtime_model import TemplatePlacementCompetition
from x5crop.report.read_models import typed_read_model


def _review_case(**kwargs):
    case = _fixture(**kwargs)
    case.prepared.phase_competition.status = PhaseFitStatus.AMBIGUOUS
    return case


class RetainedPhasePhotoFrameContractTest(unittest.TestCase):
    def test_ambiguous_parent_keeps_its_complete_raw_budget_and_output_proof(self):
        case = _review_case()
        phase = case.prepared.phase_competition
        original_best = phase.best
        batch, attempt = _produce(case)
        self.assertTrue(batch.complete)
        self.assertEqual(batch.interpretation_scope, PhotoFrameInterpretationScope.RETAINED_BEST_REVIEW)
        self.assertEqual(len(batch.assessments), phase.template.count)
        self.assertEqual(len(attempt.common_output.output_footprints), phase.template.count)
        self.assertEqual(attempt.authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(phase.status, PhaseFitStatus.AMBIGUOUS)
        self.assertIs(phase.best, original_best)
        _validate(case, batch, attempt)
        self.assertEqual(_read_common_proof(typed_read_model(batch), PhotoFrameCrossCollection), batch)

    def test_scope_cannot_be_relabelled_as_canonical(self):
        case = _review_case()
        batch, attempt = _produce(case)
        forged = replace(batch, interpretation_scope=PhotoFrameInterpretationScope.RESOLVED_PHASE)
        with self.assertRaisesRegex(ValueError, 'interpretation scope'):
            _validate(case, forged, attempt)

    def test_scope_is_required_in_serialized_proof(self):
        case = _review_case()
        batch, _ = _produce(case)
        raw = typed_read_model(batch)
        del raw['interpretation_scope']
        with self.assertRaises(ValueError):
            _read_common_proof(raw, PhotoFrameCrossCollection)

    def test_relabelled_phase_cannot_reuse_retained_output_authority(self):
        case = _review_case()
        batch, _ = _produce(case)
        case.prepared.phase_competition.status = PhaseFitStatus.RESOLVED
        with self.assertRaisesRegex(ValueError, 'interpretation scope'):
            build_photo_frame_common_output(batch, phase=case.prepared.phase_competition,
                source_geometry=case.source, lane=case.prepared.lane, layout='horizontal',
                width_authority_px=case.prepared.width_authority_px,
                height_authority_px=case.prepared.height_authority_px,
                outer_placement=case.outer, source_output_count=3)

    def test_supported_member_budgets_cannot_select_a_retained_interpretation(self):
        case = _review_case()
        _, attempt = _produce(case)
        common = attempt.common_output
        with self.assertRaisesRegex(ValueError, 'selected common output'):
            TemplatePlacementCompetition(placements=(), selected_placement_id=common.placement_id,
                runner_up_placement_id=None, state=EvidenceState.SUPPORTED, failure=None,
                common_h_output=common, common_h_authority=attempt.authority)

    def test_failed_preflight_keeps_scope_and_cost_without_a_successful_prefix(self):
        case = _review_case(maximum_bytes=1)
        batch, attempt = _produce(case)
        self.assertFalse(batch.complete)
        self.assertEqual(batch.interpretation_scope, PhotoFrameInterpretationScope.RETAINED_BEST_REVIEW)
        self.assertGreater(batch.work.planning_visit_bound, 0)
        self.assertEqual(batch.assessments, ())
        self.assertIsNone(attempt)
        _validate(case, batch, attempt)

    def test_unresolved_and_bounded_phase_cannot_start_review_collection(self):
        for status in (PhaseFitStatus.UNRESOLVED, PhaseFitStatus.BOUND_EXCEEDED):
            with self.subTest(status=status):
                inputs = _build_inputs()
                inputs.phase.status = status
                self.assertIsNone(_build_collection(inputs))


if __name__ == '__main__':
    unittest.main()
