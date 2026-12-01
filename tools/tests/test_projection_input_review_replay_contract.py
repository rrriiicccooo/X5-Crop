from __future__ import annotations

from dataclasses import replace
from unittest import TestCase

from tools.regression.report_validation import (
    _read_common_proof,
    _validate_projection_input_retention,
)
from tools.tests.template_runtime_test_support import prepared_template_lane
from tools.tests.template_test_support import phase_edge, phase_sequence_measurement
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.template_phase_competition import (
    fit_template_phase,
)
from x5crop.detection.photo_geometry.template_phase_membership import (
    build_phase_competition_scope,
)
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.detection.photo_geometry.template_phase_review import (
    IndependentPhaseReviewPortfolio,
    build_independent_phase_review,
)
from x5crop.detection.photo_geometry.template_projection_input_review import (
    select_projection_input_phase_retention,
)
from x5crop.detection.photo_geometry.template_source_domain import PhaseSourceDomain
from x5crop.domain import Box, FiniteInterval, PositiveInterval, WorkspaceExtent
from x5crop.report.read_models import typed_read_model


class ProjectionInputReviewReplayContractTests(TestCase):
    @staticmethod
    def _phase_fixture():
        lane = prepared_template_lane()
        template = lane.template_spec
        measurements = phase_sequence_measurement(
            "projection-input-replay",
            FiniteInterval(0.0, 2320.0),
        )
        measurements = replace(
            measurements,
            query=replace(measurements.query, lane_id="lane:0"),
        )
        source_domain = PhaseSourceDomain(
            "lane:0",
            Box(0, 0, 2320, 322),
            WorkspaceExtent(2320, 322),
            BoundaryAxis.X,
        )
        phase = fit_template_phase(
            (phase_edge("projection-input:start", 100.0),
             phase_edge("projection-input:end", 460.0)),
            template,
            source_domain=source_domain,
            holder_span_px=FiniteInterval(0.0, 2319.0),
            scale_px_per_mm=PositiveInterval.exact(10.0),
            sequence_measurement_sets=(measurements,),
        )
        return lane, phase

    def test_read_model_and_exact_selector_replay_accepts_raw_prefix(self):
        lane, phase = self._phase_fixture()
        portfolio = build_independent_phase_review(
            replace(lane, phase_competition=phase)
        )
        assert portfolio is not None
        self.assertIsNotNone(portfolio.projection_input_retention)
        value = typed_read_model(portfolio)
        decoded = _read_common_proof(value, IndependentPhaseReviewPortfolio)
        _validate_projection_input_retention(
            decoded,
            scopes=phase.competition_scopes,
            template=phase.template,
            phase_status=phase.status,
            projection_evaluation_count=(
                phase.receipt.candidate_direct_role_projection_evaluation_count
            ),
        )
        raw = decoded.projection_input_retention
        assert raw is not None
        raw_review = next(
            item for item in decoded.reviews if item.kind.value == "projection_input"
        )
        self.assertEqual(raw_review.phase_diagnostic.fit,
                         raw_review.phase_diagnostic.member.input_fit)
        self.assertEqual(
            tuple(item.phase_diagnostic for item in decoded.reviews
                  if item.kind.value == "projection_input"),
            raw.diagnostics,
        )

    def test_scope_identity_and_work_receipt_tampering_are_rejected(self):
        lane, phase = self._phase_fixture()
        portfolio = build_independent_phase_review(
            replace(lane, phase_competition=phase)
        )
        assert portfolio is not None
        value = typed_read_model(portfolio)
        raw = value["projection_input_retention"]
        self.assertIsNotNone(raw)
        for review in value["reviews"]:
            if review["kind"] == "projection_input":
                review["phase_diagnostic"]["scope_id"] += ":forged"
        raw["diagnostics"][0]["scope_id"] += ":forged"
        forged = _read_common_proof(value, IndependentPhaseReviewPortfolio)
        with self.assertRaisesRegex(ValueError, "selection or work receipt"):
            _validate_projection_input_retention(
                forged,
                scopes=phase.competition_scopes,
                template=phase.template,
                phase_status=phase.status,
                projection_evaluation_count=(
                    phase.receipt.candidate_direct_role_projection_evaluation_count
                ),
            )

        value = typed_read_model(portfolio)
        value["projection_input_retention"]["fit_comparison_count"] -= 1
        forged = _read_common_proof(value, IndependentPhaseReviewPortfolio)
        with self.assertRaisesRegex(ValueError, "selection or work receipt"):
            _validate_projection_input_retention(
                forged,
                scopes=phase.competition_scopes,
                template=phase.template,
                phase_status=phase.status,
                projection_evaluation_count=(
                    phase.receipt.candidate_direct_role_projection_evaluation_count
                ),
            )

    def test_bound_or_zero_projection_receipt_cannot_retain_raw_review(self):
        lane, phase = self._phase_fixture()
        portfolio = build_independent_phase_review(
            replace(lane, phase_competition=phase)
        )
        assert portfolio is not None
        with self.assertRaisesRegex(ValueError, "bound-exceeded phase"):
            _validate_projection_input_retention(
                portfolio,
                scopes=phase.competition_scopes,
                template=phase.template,
                phase_status=PhaseFitStatus.BOUND_EXCEEDED,
                projection_evaluation_count=(
                    phase.receipt.candidate_direct_role_projection_evaluation_count
                ),
            )
        with self.assertRaisesRegex(ValueError, "outside its eligible phase scope"):
            _validate_projection_input_retention(
                portfolio,
                scopes=phase.competition_scopes,
                template=phase.template,
                phase_status=phase.status,
                projection_evaluation_count=0,
            )

    def test_metadata_only_portfolio_keeps_selector_work(self):
        _lane, phase = self._phase_fixture()
        source_scope = phase.competition_scopes[0]
        unavailable_members = tuple(
            replace(member, holder_admitted=False)
            for member in source_scope.members
        )
        scope = build_phase_competition_scope(
            template=source_scope.template,
            phase_authority_px=source_scope.phase_authority_px,
            holder_span_px=source_scope.holder_span_px,
            source_domain=source_scope.source_domain,
            adjacency_relations=source_scope.adjacency_relations,
            phase_anchor_authority_ceiling=source_scope.phase_anchor_authority_ceiling,
            projection_evaluated=source_scope.projection_evaluated,
            bound_exceeded=source_scope.bound_exceeded,
            receipt=source_scope.receipt,
            members=unavailable_members,
            input_context=source_scope.input_context,
        )
        retention = select_projection_input_phase_retention(
            (scope,),
            template=scope.template,
            maximum_diagnostics=2,
        )
        assert retention is not None
        self.assertEqual(retention.diagnostics, ())
        portfolio = IndependentPhaseReviewPortfolio(
            native_phase_retention=None,
            source_clipped_phase_retention=None,
            intrinsic_refits=(),
            projection_input_retention=retention,
            reviews=(),
        )
        decoded = _read_common_proof(
            typed_read_model(portfolio), IndependentPhaseReviewPortfolio
        )
        _validate_projection_input_retention(
            decoded,
            scopes=(scope,),
            template=scope.template,
            phase_status=PhaseFitStatus.UNRESOLVED,
            projection_evaluation_count=(
                scope.receipt.candidate_direct_role_projection_evaluation_count
            ),
        )
        self.assertEqual(decoded.reviews, ())
        self.assertIsNotNone(decoded.projection_input_retention)
