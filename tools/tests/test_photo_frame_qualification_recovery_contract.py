"""Qualification gates for recovering an existing native Frame proof."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
import unittest

from tools.tests.test_current_output_qualification_contract import (
    _all_native_fixture,
    _prepared_lane,
)
from x5crop.domain import EvidenceState, FiniteInterval
from x5crop.detection.photo_geometry.source_geometry import (
    SourceGeometryReconciliation,
)
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossFailureKind,
    CrossFitStatus,
)
from x5crop.detection.photo_geometry.template_current_output import (
    InitialCrossSourceInput,
    independent_cross_recovery_source,
    qualify_current_primary,
)
from x5crop.detection.photo_geometry.template_output_qualification import (
    PhaseMemberOutputGap,
)
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    photo_frame_collection_required,
)


def _membership_incomplete_qualification(fixture=None, *, budgets=None, reconciliation=None):
    fixture = _all_native_fixture() if fixture is None else fixture
    lane, proposal, placement, own_reconciliation = _prepared_lane(
        fixture,
        budgets=budgets,
    )
    lane.cross_registration_work = replace(
        lane.cross_registration_work,
        local_refinement_scope_count=1,
        local_refinement_scopes=(),
    )
    reconciliation = own_reconciliation if reconciliation is None else reconciliation
    qualification = qualify_current_primary(
        lane,
        proposal,
        placement,
        reconciliation,
        available_temporary_bytes=1_000_000,
    )
    return qualification, lane.initial_cross_source_input, placement, reconciliation


def _contradicted_budgets(fixture):
    original = fixture.budgets[0]
    bad_edge = replace(
        original.edge_assessments[0],
        required_extent_px=original.edge_assessments[0].available_extent_px + 1.0,
        within_limit=False,
    )
    return (
        replace(
            original,
            edge_assessments=(bad_edge, *original.edge_assessments[1:]),
            state=EvidenceState.CONTRADICTED,
        ),
        *fixture.budgets[1:],
    )


class PhotoFrameQualificationRecoveryContractTest(unittest.TestCase):
    def test_resolved_cross_with_incomplete_membership_requests_existing_frame_collection(self):
        fixture = _all_native_fixture()
        lane, _proposal, _placement, _reconciliation = _prepared_lane(fixture)
        # This routing predicate only requests measurement. The qualification
        # fixture deliberately retains an unresolved historical phase; use an
        # explicit resolved scope here, without claiming any output authority.
        phase = SimpleNamespace(best=fixture.phase.best, status=PhaseFitStatus.RESOLVED)

        self.assertTrue(
            photo_frame_collection_required(
                phase,
                lane.cross_competition,
                native_budget_failed=False,
                native_cross_incomplete=True,
            )
        )
        self.assertTrue(
            photo_frame_collection_required(
                phase,
                lane.cross_competition,
                native_budget_failed=True,
                native_cross_incomplete=False,
            )
        )

    def test_frame_collection_does_not_recover_bound_cross_or_unscoped_phase(self):
        fixture = _all_native_fixture()
        lane, _proposal, _placement, _reconciliation = _prepared_lane(fixture)
        bound_cross = replace(
            lane.cross_competition,
            status=CrossFitStatus.BOUND_EXCEEDED,
            best=None,
            runner_up=None,
            winner_basis=None,
            reason="registered Cross bound exceeded",
            failure_kind=CrossFailureKind.REGISTRATION_BOUND_EXCEEDED,
        )
        self.assertFalse(
            photo_frame_collection_required(
                fixture.phase,
                bound_cross,
                native_budget_failed=False,
                native_cross_incomplete=True,
            )
        )
        unscoped_phase = replace(fixture.phase, status=PhaseFitStatus.UNRESOLVED)
        self.assertFalse(
            photo_frame_collection_required(
                unscoped_phase,
                lane.cross_competition,
                native_budget_failed=False,
                native_cross_incomplete=True,
            )
        )

    def test_frame_collection_requires_strict_boolean_outcomes(self):
        fixture = _all_native_fixture()
        lane, _proposal, _placement, _reconciliation = _prepared_lane(fixture)
        with self.assertRaises(TypeError):
            photo_frame_collection_required(
                fixture.phase,
                lane.cross_competition,
                native_budget_failed=1,
                native_cross_incomplete=True,
            )
        with self.assertRaises(TypeError):
            photo_frame_collection_required(
                fixture.phase,
                lane.cross_competition,
                native_budget_failed=False,
                native_cross_incomplete=1,
            )

    def test_membership_gap_recovers_the_original_pre_cross_source_object(self):
        qualification, capture, placement, reconciliation = (
            _membership_incomplete_qualification()
        )
        self.assertIsNotNone(capture)
        self.assertIsNotNone(qualification.evidence)
        self.assertEqual(
            qualification.evidence.check.gap,
            PhaseMemberOutputGap.CROSS_MEMBERSHIP_INCOMPLETE,
        )
        self.assertNotEqual(
            capture.source_geometry.height_state,
            placement.source_scan_geometry.height_state,
        )
        recovered = independent_cross_recovery_source(
            qualification,
            capture,
            source_output_count=placement.output_slot_count,
        )
        self.assertIs(recovered, capture.source_geometry)
        self.assertIs(
            qualification.evidence.source_reconciliation.source_for_lane(
                placement.lane_id,
            ),
            placement.source_scan_geometry,
        )
        self.assertEqual(len(reconciliation.lane_ids), 1)

    def test_recovery_rejects_a_foreign_initial_capture(self):
        fixture = _all_native_fixture()
        qualification, _capture, placement, _reconciliation = (
            _membership_incomplete_qualification(fixture)
        )
        foreign_fixture = _all_native_fixture(1)
        foreign_capture = InitialCrossSourceInput(
            foreign_fixture.cross_context.initial_source_scan_geometry,
        )
        with self.assertRaises(ValueError):
            independent_cross_recovery_source(
                qualification,
                foreign_capture,
                source_output_count=placement.output_slot_count,
            )

    def test_holder_admission_failure_cannot_enter_cross_recovery(self):
        fixture = _all_native_fixture()
        lane, proposal, placement, reconciliation = _prepared_lane(fixture)
        lane.phase_input.holder_span_px = FiniteInterval(-1.0, 1.0)
        qualification = qualify_current_primary(
            lane,
            proposal,
            placement,
            reconciliation,
            available_temporary_bytes=1_000_000,
        )
        self.assertIsNotNone(qualification.evidence)
        self.assertEqual(
            qualification.evidence.check.gap,
            PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE,
        )
        self.assertIsNone(
            independent_cross_recovery_source(
                qualification,
                lane.initial_cross_source_input,
                source_output_count=placement.output_slot_count,
            )
        )

    def test_budget_failure_with_complete_cross_cannot_enter_cross_recovery(self):
        fixture = _all_native_fixture()
        budgets = _contradicted_budgets(fixture)
        lane, proposal, placement, reconciliation = _prepared_lane(
            fixture,
            budgets=budgets,
        )
        qualification = qualify_current_primary(
            lane,
            proposal,
            placement,
            reconciliation,
            available_temporary_bytes=1_000_000,
        )
        self.assertIsNotNone(qualification.evidence)
        self.assertEqual(
            qualification.evidence.check.gap,
            PhaseMemberOutputGap.OUTPUT_BUDGET_UNAVAILABLE,
        )
        self.assertIsNone(
            independent_cross_recovery_source(
                qualification,
                lane.initial_cross_source_input,
                source_output_count=placement.output_slot_count,
            )
        )

    def test_recovery_requires_evaluated_qualification_and_exact_output_count(self):
        fixture = _all_native_fixture()
        lane, proposal, placement, reconciliation = _prepared_lane(
            fixture,
            initial_input=None,
            initial_input_work_bound=0,
        )
        unevaluated = qualify_current_primary(
            lane,
            proposal,
            placement,
            reconciliation,
            available_temporary_bytes=1_000_000,
        )
        self.assertIsNone(unevaluated.evidence)
        self.assertIsNone(
            independent_cross_recovery_source(
                unevaluated,
                None,
                source_output_count=placement.output_slot_count,
            )
        )

        qualification, capture, placement, _reconciliation = (
            _membership_incomplete_qualification(fixture)
        )
        self.assertIsNone(
            independent_cross_recovery_source(
                qualification,
                capture,
                source_output_count=placement.output_slot_count - 1,
            )
        )
        self.assertIsNone(
            independent_cross_recovery_source(
                None,
                capture,
                source_output_count=placement.output_slot_count,
            )
        )

    def test_recovery_requires_a_single_lane_source_reconciliation(self):
        fixture = _all_native_fixture()
        lane, _proposal, placement, _reconciliation = _prepared_lane(fixture)
        multi_lane = SourceGeometryReconciliation(
            (placement.lane_id, "other-lane"),
            (placement.source_scan_geometry, placement.source_scan_geometry),
        )
        qualification, capture, _placement, _ = _membership_incomplete_qualification(
            fixture,
            reconciliation=multi_lane,
        )
        self.assertIsNotNone(qualification.evidence)
        self.assertIsNone(
            independent_cross_recovery_source(
                qualification,
                capture,
                source_output_count=placement.output_slot_count,
            )
        )


if __name__ == "__main__":
    unittest.main()
