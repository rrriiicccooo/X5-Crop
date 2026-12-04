from __future__ import annotations

from dataclasses import replace
from unittest import TestCase

from tools.regression.report_validation import (
    _read_common_proof,
    _validate_independent_phase_context,
    _validate_independent_phase_review,
    _validate_projection_input_retention,
)
from tools.tests.template_runtime_test_support import prepared_template_lane
from tools.tests.template_test_support import (
    phase_edge,
    phase_sequence_measurement,
)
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
        # Scope IDs are report identities. Keep interval scalars in the same
        # float-normalized form as JSON proof decoding.
        scopes = tuple(
            build_phase_competition_scope(
                template=scope.template,
                phase_authority_px=scope.phase_authority_px,
                holder_span_px=(
                    None
                    if scope.holder_span_px is None
                    else FiniteInterval(
                        float(scope.holder_span_px.minimum),
                        float(scope.holder_span_px.maximum),
                    )
                ),
                source_domain=scope.source_domain,
                adjacency_relations=scope.adjacency_relations,
                phase_anchor_authority_ceiling=scope.phase_anchor_authority_ceiling,
                projection_evaluated=scope.projection_evaluated,
                bound_exceeded=scope.bound_exceeded,
                receipt=scope.receipt,
                members=scope.members,
                input_context=scope.input_context,
            )
            for scope in phase.competition_scopes
        )
        phase = replace(
            phase,
            competition_scopes=scopes,
            competition_scope_evaluations=tuple(scope.scope_id for scope in scopes),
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
            source_lane_id="lane:0",
            source_extent=WorkspaceExtent(2320, 322),
            source_width_axis=BoundaryAxis.X,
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

    def test_selected_raw_scope_must_match_lane_extent_and_width_axis(self):
        lane, phase = self._phase_fixture()
        portfolio = build_independent_phase_review(
            replace(lane, phase_competition=phase)
        )
        assert portfolio is not None
        decoded = _read_common_proof(
            typed_read_model(portfolio), IndependentPhaseReviewPortfolio
        )
        selector_args = {
            "portfolio": decoded,
            "scopes": phase.competition_scopes,
            "template": phase.template,
            "phase_status": phase.status,
            "projection_evaluation_count": (
                phase.receipt.candidate_direct_role_projection_evaluation_count
            ),
        }
        with self.assertRaisesRegex(ValueError, "lane, extent, or width axis"):
            _validate_projection_input_retention(
                **selector_args, source_lane_id="foreign:0"
            )
        with self.assertRaisesRegex(ValueError, "lane, extent, or width axis"):
            _validate_projection_input_retention(
                **selector_args, source_extent=WorkspaceExtent(300, 300)
            )
        with self.assertRaisesRegex(ValueError, "lane, extent, or width axis"):
            _validate_projection_input_retention(
                **selector_args, source_width_axis=BoundaryAxis.Y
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
        # A final bound can retain old projected producer scopes and their
        # cumulative cost.  It simply cannot resurrect a new raw Review.
        _validate_projection_input_retention(
            None,
            scopes=phase.competition_scopes,
            template=phase.template,
            phase_status=PhaseFitStatus.BOUND_EXCEEDED,
            projection_evaluation_count=(
                phase.receipt.candidate_direct_role_projection_evaluation_count
            ),
        )
        production_record = {
            "independent_phase_review": None,
            "phase_competition_scopes": typed_read_model(phase.competition_scopes),
            "phase_status": PhaseFitStatus.BOUND_EXCEEDED.value,
            "template_id": phase.template.template_id,
            "template_spec": typed_read_model(phase.template),
            "lane_id": "lane:0",
        }
        self.assertIsNone(
            _validate_independent_phase_review(
                production_record,
                expected_source_extent=WorkspaceExtent(2320, 322),
                matched_holder=None,
            )
        )
        with self.assertRaisesRegex(ValueError, "outside its eligible phase scope"):
            _validate_projection_input_retention(
                portfolio,
                scopes=phase.competition_scopes,
                template=phase.template,
                phase_status=PhaseFitStatus.BOUND_EXCEEDED,
                projection_evaluation_count=(
                    phase.receipt.candidate_direct_role_projection_evaluation_count
                ),
            )
        production_record["independent_phase_review"] = typed_read_model(portfolio)
        with self.assertRaisesRegex(ValueError, "outside its eligible phase scope"):
            _validate_independent_phase_review(
                production_record,
                expected_source_extent=WorkspaceExtent(2320, 322),
                matched_holder=None,
            )
        with self.assertRaisesRegex(ValueError, "outside its eligible phase scope"):
            _validate_projection_input_retention(
                portfolio,
                scopes=phase.competition_scopes,
                template=phase.template,
                phase_status=phase.status,
                projection_evaluation_count=0,
            )

    def test_history_template_scope_is_preserved_but_not_selected(self):
        _lane, phase = self._phase_fixture()
        current_scope = phase.competition_scopes[0]
        current_members = tuple(
            replace(member, holder_admitted=False)
            for member in current_scope.members
        )
        current_scope = build_phase_competition_scope(
            template=current_scope.template,
            phase_authority_px=current_scope.phase_authority_px,
            holder_span_px=current_scope.holder_span_px,
            source_domain=current_scope.source_domain,
            adjacency_relations=current_scope.adjacency_relations,
            phase_anchor_authority_ceiling=current_scope.phase_anchor_authority_ceiling,
            projection_evaluated=current_scope.projection_evaluated,
            bound_exceeded=current_scope.bound_exceeded,
            receipt=current_scope.receipt,
            members=current_members,
            input_context=current_scope.input_context,
        )
        historical_template = replace(
            phase.template,
            nominal_gap_px=FiniteInterval(20.5, 20.5),
        )
        historical_measurement = phase_sequence_measurement(
            "history-template", FiniteInterval(0.0, 300.0)
        )
        historical_measurement = replace(
            historical_measurement,
            query=replace(historical_measurement.query, lane_id="history:0"),
        )
        historical_domain = PhaseSourceDomain(
            "history:0",
            Box(0, 0, 300, 300),
            WorkspaceExtent(300, 300),
            BoundaryAxis.X,
        )
        historical_phase = fit_template_phase(
            (phase_edge("history:start", 40.0), phase_edge("history:end", 140.0)),
            historical_template,
            source_domain=historical_domain,
            holder_span_px=FiniteInterval(0.0, 299.0),
            scale_px_per_mm=PositiveInterval.exact(1.0),
            sequence_measurement_sets=(historical_measurement,),
        )
        historical_scope = historical_phase.competition_scopes[0]
        historical_scope = build_phase_competition_scope(
            template=historical_scope.template,
            phase_authority_px=historical_scope.phase_authority_px,
            holder_span_px=(
                None
                if historical_scope.holder_span_px is None
                else FiniteInterval(
                    float(historical_scope.holder_span_px.minimum),
                    float(historical_scope.holder_span_px.maximum),
                )
            ),
            source_domain=historical_scope.source_domain,
            adjacency_relations=historical_scope.adjacency_relations,
            phase_anchor_authority_ceiling=historical_scope.phase_anchor_authority_ceiling,
            projection_evaluated=historical_scope.projection_evaluated,
            bound_exceeded=historical_scope.bound_exceeded,
            receipt=historical_scope.receipt,
            members=historical_scope.members,
            input_context=historical_scope.input_context,
        )
        scopes = (historical_scope, current_scope)
        retention = select_projection_input_phase_retention(
            scopes,
            template=phase.template,
            maximum_diagnostics=2,
        )
        assert retention is not None
        self.assertEqual(retention.diagnostics, ())
        self.assertEqual(retention.scope_scan_count, 4)
        portfolio = IndependentPhaseReviewPortfolio(
            native_phase_retention=None,
            source_clipped_phase_retention=None,
            intrinsic_refits=(),
            projection_input_retention=retention,
            reviews=(),
        )
        _validate_projection_input_retention(
            portfolio,
            scopes=scopes,
            template=phase.template,
            phase_status=PhaseFitStatus.UNRESOLVED,
            projection_evaluation_count=(
                current_scope.receipt.candidate_direct_role_projection_evaluation_count
            ),
        )
        production_record = {
            "independent_phase_review": typed_read_model(portfolio),
            "phase_competition_scopes": typed_read_model(scopes),
            "phase_status": PhaseFitStatus.UNRESOLVED.value,
            "template_id": phase.template.template_id,
            "template_spec": typed_read_model(phase.template),
            "lane_id": "lane:0",
        }
        self.assertIsNotNone(
            _validate_independent_phase_review(
                production_record,
                expected_source_extent=WorkspaceExtent(2320, 322),
                matched_holder=None,
                source_width_axis=BoundaryAxis.X,
            )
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
            source_lane_id="lane:0",
            source_extent=WorkspaceExtent(2320, 322),
            source_width_axis=BoundaryAxis.X,
        )
        self.assertEqual(decoded.reviews, ())
        self.assertIsNotNone(decoded.projection_input_retention)
        value = typed_read_model(portfolio)
        with self.assertRaisesRegex(ValueError, "lacks complete source scopes"):
            _validate_independent_phase_review(
                {"independent_phase_review": value},
                expected_source_extent=WorkspaceExtent(2320, 322),
                matched_holder=None,
            )

    def test_raw_review_requires_explicit_current_template_identity(self):
        lane, phase = self._phase_fixture()
        portfolio = build_independent_phase_review(
            replace(lane, phase_competition=phase)
        )
        assert portfolio is not None
        record = {
            "independent_phase_review": typed_read_model(portfolio),
            "phase_competition_scopes": typed_read_model(phase.competition_scopes),
            "phase_status": phase.status.value,
            "template_id": phase.template.template_id,
            "lane_id": "lane:0",
        }
        with self.assertRaisesRegex(ValueError, "lacks complete source scopes"):
            _validate_independent_phase_review(
                record,
                expected_source_extent=WorkspaceExtent(2320, 322),
                matched_holder=None,
            )

        record["template_spec"] = typed_read_model(phase.template)
        record["template_id"] = "forged-current-template-id"
        with self.assertRaisesRegex(ValueError, "scalar identity"):
            _validate_independent_phase_review(
                record,
                expected_source_extent=WorkspaceExtent(2320, 322),
                matched_holder=None,
            )

    def test_deleting_portfolio_does_not_hide_a_bad_current_template_identity(self):
        _lane, phase = self._phase_fixture()
        record = {
            "independent_phase_review": None,
            "phase_competition_scopes": typed_read_model(phase.competition_scopes),
            "phase_status": phase.status.value,
            "template_id": "forged-current-template-id",
            "template_spec": typed_read_model(phase.template),
            "lane_id": "lane:0",
        }
        with self.assertRaisesRegex(ValueError, "scalar identity"):
            _validate_independent_phase_review(
                record,
                expected_source_extent=WorkspaceExtent(2320, 322),
                matched_holder=None,
            )

    def test_deleted_portfolio_still_requires_current_template_between_reports(self):
        _lane, phase = self._phase_fixture()
        template = typed_read_model(phase.template)
        development = {
            "lane_id": "lane:0",
            "phase_competition": typed_read_model(phase),
            "template_spec": template,
        }
        production = {
            "independent_phase_review": None,
            "phase_competition_scopes": typed_read_model(phase.competition_scopes),
            "current_competition_scope_id": phase.current_competition_scope_id,
            "template_spec": template,
        }
        for missing in (development, production):
            value = missing.pop("template_spec")
            try:
                with self.subTest(missing="development" if missing is development else "production"):
                    with self.assertRaisesRegex(ValueError, "current template changed between reports"):
                        _validate_independent_phase_context(
                            development, production, measurement={}, layout="horizontal",
                            source_extent=WorkspaceExtent(2320, 322),
                        )
            finally:
                missing["template_spec"] = value
