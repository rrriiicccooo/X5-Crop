from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from dataclasses import replace
import io
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.regression.accuracy import DEVELOPMENT_GOLD_COHORT_PATH
from tools.regression import gold_analysis
from tools.tests.git_environment_support import isolated_git_environment
from tools.tests.template_runtime_test_support import retained_proposal_fixture
from x5crop.report.read_models import typed_read_model
from tools.regression.gold_analysis import (
    ANALYSIS_RECORD_SCHEMA,
    COMPARATOR_SOURCE_PATHS,
    RETAINED_PLACEMENT_SCOPE,
    _analysis_identity,
    _axis_guard_calibration,
    _enclosing_support_aperture_center_calibration,
    _fit_mixed_axis_guard,
    _nominal_pitch_calibration,
    _retained_placement_summary,
    _retained_placement_gold_labels,
    _round_outward,
    _round_outward_lower,
    _runtime_budget_state,
    _source_variation_summary,
    _source_manifest_identity,
    _summary,
    enclosing_support_aperture_center_observation,
    line_axis_position,
    main as gold_analysis_main,
    optimization_stage_index,
    sequence_boundary_diagnostics,
    validate_gold_analysis_artifacts,
)
from x5crop.formats import (
    ENCLOSING_SUPPORT_APERTURE_CALIBRATION_SPEC,
    format_spec,
)


class GoldAnalysisContractTest(unittest.TestCase):
    def test_each_report_and_tiff_replay_restores_the_callers_fact_counters_even_on_failure(self):
        from tools.regression import report_validation
        from x5crop.run_local_identity import run_local_id, source_identity_scope

        def allocate(key):
            return run_local_id('stock-divider-face', key)

        def report(record):
            self.assertEqual(allocate(record), 'stock-divider-face:1')
            self.assertEqual(allocate(record), 'stock-divider-face:1')
            self.assertEqual(allocate((record, 'other')), 'stock-divider-face:2')
            if record == 'invalid':
                raise ValueError('unrelated failure')

        def task(record):
            self.assertEqual(allocate(record), 'stock-divider-face:1')
            report_validation.validate_current_report_record('nested')
            self.assertEqual(allocate((record, 'other')), 'stock-divider-face:2')
            raise ValueError('stop before CLI')

        with (source_identity_scope(),
              patch.object(report_validation, '_validate_current_report_record', side_effect=report),
              patch.object(gold_analysis, '_physical_prior_diagnostic', side_effect=task)):
            self.assertEqual(allocate('parent'), 'stock-divider-face:1')
            with self.assertRaisesRegex(ValueError, 'unrelated failure'):
                report_validation.validate_current_report_record('invalid')
            for key in ('first', 'second'):
                report_validation.validate_current_report_record(key)
                with self.assertRaisesRegex(ValueError, 'stop before CLI'):
                    gold_analysis.run_gold_analysis_task(key)
            self.assertEqual(allocate('following'), 'stock-divider-face:2')

    def test_runtime_budget_uses_its_receipt_not_gold_or_decision(self) -> None:
        self.assertEqual(_runtime_budget_state([], expected_count=2), "not_evaluated")
        self.assertEqual(
            _runtime_budget_state([{"state": "supported"}], expected_count=2),
            "incomplete",
        )
        self.assertEqual(
            _runtime_budget_state([{"state": "supported"}], expected_count=1),
            "passed",
        )
        self.assertEqual(
            _runtime_budget_state(
                [{"state": "supported"}, {"state": "contradicted"}], expected_count=2,
            ),
            "failed",
        )
        with self.assertRaisesRegex(ValueError, "invalid assessment state"):
            _runtime_budget_state([{"state": "unavailable"}], expected_count=1)

    @classmethod
    def setUpClass(cls) -> None:
        cls.records = {
            row["sample_id"]: row
            for row in (
                json.loads(line)
                for line in DEVELOPMENT_GOLD_COHORT_PATH.read_text(
                    encoding="utf-8"
                ).splitlines()
                if line.strip()
            )
        }

    def test_stage_index_is_gold_only_and_keeps_irregular_nominal_separate(
        self,
    ) -> None:
        core = optimization_stage_index(self.records["S001"])
        irregular = optimization_stage_index(self.records["S098"])

        self.assertEqual(core["stage"], "stage1_core_nominal")
        self.assertEqual(core["reasons"], [])
        self.assertEqual(irregular["stage"], "stage2_harder_nominal")
        self.assertIn("gold_lattice_residual_over_2_percent", irregular["reasons"])

    def test_aperture_ratio_uses_each_declared_axis_scale(self) -> None:
        diagnostic = gold_analysis._physical_prior_diagnostic(self.records["S051"])
        self.assertNotEqual(diagnostic["sequence_scale_px_per_nominal_mm"],
                            diagnostic["cross_scale_px_per_nominal_mm"])
        physical_ratios = [width / height for width, height in zip(
            diagnostic["holder_normalized_frame_width_estimates_mm"],
            diagnostic["holder_normalized_frame_height_estimates_mm"], strict=True)]
        self.assertTrue(physical_ratios)
        self.assertEqual(diagnostic["frame_ratio_measurements"], physical_ratios)

    def test_all_registered_aperture_ratios_reproduce_the_frozen_physical_cohort(self) -> None:
        records = tuple({**record,
            "physical_prior_diagnostic": gold_analysis._physical_prior_diagnostic(record)}
            for record in self.records.values())
        diagnostics = gold_analysis._unique_source_physical_diagnostics(records)
        calibrated_formats = set()
        for format_id in sorted({item["format_id"] for item in diagnostics}):
            if format_spec(format_id).frame.aperture_aspect_ratio is None:
                continue
            with self.subTest(format_id=format_id):
                result = gold_analysis._physical_format_summary(format_id,
                    tuple(item for item in diagnostics if item["format_id"] == format_id),
                    cohort_sha256=None, nominal_pitch_diagnostics=())
                calibration = result["aperture_aspect_ratio_calibration"]
                self.assertTrue(calibration["registered_matches_derived"])
                calibrated_formats.add(format_id)
        self.assertEqual(calibrated_formats, {"135", "half", "120-66", "120-67"})

    def test_physical_frame_calibration_requires_both_direct_shared_edges(self) -> None:
        original = self.records["S051"]
        before = gold_analysis._physical_prior_diagnostic(original)
        self.assertTrue(before["frame_ratio_measurements"])
        for edge_index in (0, 1):
            for basis in ("visible_content_limit", "human_width_estimate"):
                with self.subTest(edge_index=edge_index, basis=basis):
                    record = deepcopy(original)
                    record["confirmed_geometry"]["shared_edges"][edge_index]["review_basis"] = basis
                    diagnostic = gold_analysis._physical_prior_diagnostic(record)
                    for key in (
                        "frame_ratio_measurements",
                        "holder_normalized_frame_width_estimates_mm",
                        "holder_normalized_frame_height_estimates_mm",
                        "frame_width_prior_containment",
                        "frame_height_prior_containment",
                    ):
                        self.assertEqual(diagnostic[key], [])
                    self.assertEqual(diagnostic["excluded_frame_count"],
                        before["excluded_frame_count"] + len(before["frame_ratio_measurements"]))
                    # The shared edges do not authorize these independent
                    # longitudinal measurements, so their facts stay usable.
                    for key in (
                        "holder_normalized_separator_gap_estimates_mm",
                        "separator_gap_prior_containment",
                        "holder_normalized_pitch_estimates_mm",
                        "pitch_prior_containment",
                        "excluded_separator_count",
                    ):
                        self.assertEqual(diagnostic[key], before[key])

    def test_sequence_diagnostic_separates_binding_from_observation(self) -> None:
        geometry = self.records["S001"]["confirmed_geometry"]
        pool = {line["line_id"]: line for line in geometry["boundary_pool"]}
        first = geometry["slots"][0]["reference_geometry"]
        trace = (
            float(geometry["coordinate_system"]["canonical_extent"]["height"])
            - 1.0
        ) / 2.0
        start = line_axis_position(
            geometry,
            pool[first["start_boundary_id"]],
            axis="sequence",
            reference_trace_px=trace,
        )
        end = line_axis_position(
            geometry,
            pool[first["end_boundary_id"]],
            axis="sequence",
            reference_trace_px=trace,
        )

        def observation(identity: str, role: str, position: float) -> dict[str, object]:
            return {
                "observation_id": identity,
                "reference_trace_px": trace,
                "canonical_position_px": position,
                "full_position_interval_px": {
                    "minimum": position - 0.5,
                    "maximum": position + 0.5,
                },
                "qualified_anchor_roles": [role],
            }

        bindings: list[dict[str, str] | None] = [
            None
        ] * (2 * int(geometry["count"]))
        bindings[0] = {"observation_id": "start-observation"}
        frames = [
            {
                "start": {"canonical_position_px": 0.0},
                "end": {"canonical_position_px": 0.0},
            }
            for _ in geometry["slots"]
        ]
        frames[0]["start"]["canonical_position_px"] = start
        frames[0]["end"]["canonical_position_px"] = end
        lane = {
            "observations": {
                "sequence_edges": [
                    observation("start-observation", "start", start),
                    observation("unbound-end-observation", "end", end),
                ]
            },
            "phase_competition": {
                "status": "resolved",
                "best": {
                    "role_bindings": bindings,
                },
            },
            "placement_competition": {
                "selected_placement_id": "selected",
                "placements": [
                    {
                        "placement_id": "selected",
                        "frames": frames,
                    }
                ],
            },
        }

        diagnostics = sequence_boundary_diagnostics(
            geometry,
            lane,
            placement_state="supported",
        )

        self.assertEqual(diagnostics[0]["diagnostic_class"], "observed_and_bound")
        self.assertEqual(diagnostics[1]["diagnostic_class"], "observed_but_unbound")
        self.assertEqual(
            diagnostics[2]["diagnostic_class"],
            "template_inferred_without_gold_observation",
        )
        self.assertTrue(all(item["resolution"] == "resolved" for item in diagnostics))

    def test_selected_common_phase_output_keeps_the_native_members_as_interpretations(self):
        retained = {"placement_id": "native-member"}
        competition = {"selected_placement_id": "common-phase-placement:1", "placements": [retained]}
        lane = {"placement_competition": competition}
        self.assertIsNone(gold_analysis._selected_native_placement(lane,
            common_phase_placement_id="common-phase-placement:1"))
        with self.assertRaisesRegex(ValueError, "selected placement identity"):
            gold_analysis._selected_native_placement(lane, common_phase_placement_id="other-output")
        competition["selected_placement_id"] = retained["placement_id"]
        self.assertIs(gold_analysis._selected_native_placement(lane,
            common_phase_placement_id="common-phase-placement:1"), retained)

    @staticmethod
    def _analysis_record(
        sample_id: str,
        *,
        source_sha256: str,
        role: str,
        decision: str,
        candidate: str,
        unsafe_auto: bool,
        physical_frame_id: str,
        proposal: str | None = None,
    ) -> dict[str, object]:
        proposal = candidate if proposal is None else proposal
        contract_passed = not unsafe_auto and not (
            role == "nominal" and decision == "needs_review"
        )
        frame_unsafe = candidate == "unsafe"
        proposal_frame_unsafe = proposal == "unsafe"
        fixture = retained_proposal_fixture("placement:primary")
        retained_proposal = typed_read_model(fixture)
        plan = fixture.composition
        source_placement_state = (
            "unavailable" if candidate == "not_available" else "supported"
        )
        runtime_pipeline_outcome = (
            "proposal_unavailable"
            if proposal == "not_available"
            else "proposal_generated_eligibility_withheld"
            if source_placement_state != "supported"
            else "eligible_candidate_needs_review"
            if decision == "needs_review"
            else "approved_auto"
        )
        return {
            "record_schema": ANALYSIS_RECORD_SCHEMA,
            "reference_frame_ordinals": {physical_frame_id: 1},
            "sample_id": sample_id,
            "source_sha256": source_sha256,
            "format_id": "135",
            "count": 1,
            "cohort_role": role,
            "optimization_stage": {
                "stage": (
                    "stage3_challenge"
                    if role == "challenge"
                    else "stage1_core_nominal"
                )
            },
            "decision_status": decision,
            "final_review_reasons": [],
            "runtime_budget_state": "not_evaluated",
            "runtime_budget_assessments": [],
            "runtime_budget_gate": {
                "evaluated": False, "blocks": False, "state": "unavailable",
            },
            "runtime_ratio_height_authorities": [{
                "lane_id": "lane:0",
                "state": "unavailable", "failure_kind": "aperture_aspect_ratio_authority_unavailable",
                "blocks_cross_resolution": False, "consumed_for_cross_inference": False,
            }],
            "release_detection_gate_passed": contract_passed,
            "release_detection_gate_failure": (
                None if contract_passed else "synthetic contract failure"
            ),
            "proposal_generation_state": (
                "unavailable" if proposal == "not_available" else "generated"
            ),
            "proposal_generation_failure_gap": (
                "complete_placement_unavailable"
                if proposal == "not_available"
                else None
            ),
            "proposal_geometry_conformance": proposal,
            "proposal_geometry_failure": (
                "synthetic proposal failure" if proposal_frame_unsafe else None
            ),
            "candidate_geometry_conformance": candidate,
            "candidate_geometry_failure": (
                "synthetic candidate failure" if frame_unsafe else None
            ),
            "retained_placement_scope": RETAINED_PLACEMENT_SCOPE,
            "retained_placement_gold_labels": [{
                "placement_id": "placement:primary", "lane_id": "lane:0",
                "role": "primary", "generation_state": "generated",
                "generation_failure": None,
                "output_footprints": typed_read_model(plan.windows),
                "composition_supported": plan.supported,
                "composition_inferred_cycle_px": plan.inferred_cycle_px,
                "composition_member_ids": [[b.geometry_id for b in w.member_budgets] for w in plan.windows],
                "direct_use_budget_assessments": retained_proposal["direct_use_budget_assessments"],
                "budget_state": _runtime_budget_state(retained_proposal["direct_use_budget_assessments"], expected_count=1),
                "acceptability_features": retained_proposal["acceptability_features"],
                "geometry_conformance": proposal,
                "geometry_failure": "unsafe" if proposal_frame_unsafe else None,
                "frame_diagnostics": [],
            }] if proposal != "not_available" else [],
            "unsafe_approved_auto": unsafe_auto,
            "nominal_auto_goal_passed": (
                role == "nominal" and decision == "approved_auto" and not unsafe_auto
            ),
            "challenge_capability_outcome": (
                "needs_review_with_unsafe_candidate"
                if role == "challenge" and decision == "needs_review"
                else None
            ),
            "runtime_pipeline_outcome": runtime_pipeline_outcome,
            "source_placement_state": source_placement_state,
            "phase_status": "resolved",
            "phase_failure_kind": None,
            "native_endpoint_connection_diagnostic": None,
            "native_boundary_association_diagnostic": {
                "reference_boundaries": [], "member_count": 0, "qualified_member_count": 0,
                "member_output_evaluation_state": "evaluated",
                "physically_refuted_member_count": 0, "common_obligation_member_count": 0,
                "complete_output_state": "unavailable", "complete_common_output_count": 0,
                "coordinate_or_coverage_members": [], "mixed_sign_members": [],
                "unbound_holder_terminal_members": [], "conditioned_ordinal_conflicts": [],
            },
            "global_lattice_authority_state": "supported",
            "global_lattice_authority_basis": "direct_role_system",
            "source_frame_width_authority_state": "supported",
            "source_frame_width_authority_placement_scope": (
                "resolved_placement"
            ),
            "source_frame_width_authority_basis": (
                "independent_complete_frames"
            ),
            "source_frame_width_authority_failure_kind": None,
            "frame_width_inference_state": None,
            "frame_width_inference_authority_basis": None,
            "frame_width_inference_failure_kind": None,
            "coarse_enclosing_resolution_state": "supported",
            "coarse_enclosing_resolution_failure_kind": None,
            "coarse_enclosing_candidate_measurement_bases": [
                "sharp_transition"
            ],
            "coarse_enclosing_selected_measurement_basis": (
                "sharp_transition"
            ),
            "lattice_parameter_fit_basis": "bounded_direct_least_squares",
            "calibrated_nominal_grid_evidence_state": None,
            "calibrated_nominal_grid_evidence_failure_kind": None,
            "calibrated_nominal_grid_authority_state": "not_applicable",
            "calibrated_nominal_grid_authority_failure_kind": None,
            "enclosing_support_aperture_authority_state": "not_applicable",
            "enclosing_support_aperture_authority_failure_kind": None,
            "enclosing_support_aperture_center_observation": None,
            "candidate_nominal_grid_solve_count": 0,
            "candidate_nominal_grid_solve_success_count": 0,
            "selected_direct_role_projection_evaluation_count": 0,
            "selected_direct_role_projection_binding_count": 0,
            "selected_nominal_grid_solve_count": 0,
            "selected_nominal_grid_solve_success_count": 0,
            "cross_status": "resolved",
            "cross_failure_kind": None,
            "cross_failure_reason": None,
            "cross_longitudinal_projection_authority_state": "supported",
            "cross_longitudinal_projection_authority_basis": (
                "source_spanning_continuous"
            ),
            "cross_longitudinal_projection_failure_kind": None,
            "placement_failure_gap": None,
            "selected_cross_boundary_use": "aperture_pair",
            "duration_seconds": 1.0,
            "boundary_diagnostics": [],
            "frame_proposal_geometry_diagnostics": [
                {
                    "frame_index": 1,
                    "physical_frame_id": physical_frame_id,
                    "has_frame_overlap": True,
                    "inward_failure_sides": (
                        ["sequence_start"] if proposal_frame_unsafe else []
                    ),
                }
            ] if proposal != "not_available" else [],
            "frame_candidate_geometry_diagnostics": [
                {
                    "frame_index": 1,
                    "physical_frame_id": physical_frame_id,
                    "has_frame_overlap": True,
                    "inward_failure_sides": (
                        ["sequence_start"] if frame_unsafe else []
                    ),
                }
            ] if candidate != "not_available" else [],
            "physical_prior_diagnostic": {
                "source_sha256": source_sha256,
                "format_id": "135",
                "count": 1,
                "scan_canvas_outcome": "supported",
                "scan_canvas_matching_profile_ids": ["135_standard"],
                "scan_canvas_profile_id": "135_standard",
                "nearest_scan_canvas_profile_id": "135_standard",
                "scan_canvas_aspect_error_ratio": 0.0,
                "scan_canvas_scale_authority_supported": True,
                "dimension_estimate_basis": (
                    "gold_native_geometry_divided_by_selected_nominal_holder_axis_scale"
                ),
                "sequence_scale_px_per_nominal_mm": 100.0,
                "cross_scale_px_per_nominal_mm": 100.0,
                "frame_ratio_measurements": [1.5],
                "holder_normalized_frame_width_estimates_mm": [36.0],
                "holder_normalized_frame_height_estimates_mm": [24.0],
                "frame_width_prior_containment": [True],
                "frame_height_prior_containment": [True],
                "excluded_frame_count": 0,
                "holder_normalized_separator_gap_estimates_mm": [2.0],
                "separator_gap_prior_containment": [True],
                "holder_normalized_pitch_estimates_mm": [38.0],
                "pitch_prior_containment": [True],
                "excluded_separator_count": 0,
                "cross_corridor": {
                    "available": True,
                    "trace_count": 3,
                    "top_outside_trace_count": 0,
                    "bottom_outside_trace_count": 0,
                    "maximum_top_outside_px": 0.0,
                    "maximum_bottom_outside_px": 0.0,
                },
            },
        }

    def test_native_association_summary_preserves_scope_and_shared_member_groups(self):
        record = self._analysis_record("A", source_sha256="a" * 64, role="nominal", decision="needs_review",
            candidate="safe", unsafe_auto=False, physical_frame_id="physical:A")
        record["native_boundary_association_diagnostic"].update(
            reference_boundaries=[{"signal_class": "aggregate_raw_only"}], member_count=12, qualified_member_count=2,
            coordinate_or_coverage_members=[{"member_key": ["scope", 1]}],
            mixed_sign_members=[{"member_key": ["scope", 1]}],
            unbound_holder_terminal_members=[{"member_key": ["scope", 1]}])
        summary = _summary((record,), {"fixture": True})["native_boundary_association"]
        self.assertEqual(summary["signal_class_counts"], {"aggregate_raw_only": 1})
        task = summary["tasks"][0]
        self.assertEqual((task["member_count"], task["qualified_member_count"]), (12, 2))
        self.assertEqual(task["complete_output_state"], "unavailable")
        self.assertEqual(task["complete_common_output_count"], 0)
        self.assertEqual([task[group + "_count"] for group in (
            "coordinate_or_coverage_members", "mixed_sign_members", "unbound_holder_terminal_members")], [1, 1, 1])

    def test_missed_slot_survives_unsafe_summary_and_count_comparison(self) -> None:
        records = [self._analysis_record(
            name, source_sha256="a" * 64, role="nominal", decision="approved_auto",
            candidate=state, proposal=state, unsafe_auto=state == "unsafe", physical_frame_id="B1|B2",
        ) for name, state in (("miss", "unsafe"), ("hit", "safe"))]
        for kind in ("candidate", "proposal"):
            frame, = records[0][f"frame_{kind}_geometry_diagnostics"]
            frame.update(has_frame_overlap=False, inward_failure_sides=[])
        summary = _summary(records, {"fixture": True})
        failure, = summary["unsafe_approved_auto_diagnostics"]
        self.assertEqual(failure["unsafe_frame_diagnostics"], records[0]["frame_candidate_geometry_diagnostics"])
        self.assertEqual(summary["count_variant_candidate_safety_mismatch_count"], 1)
        self.assertEqual(summary["count_variant_proposal_safety_mismatch_count"], 1)
        self.assertEqual(summary["count_variant_shared_frame_count"], 1)
        self.assertEqual(summary["count_variant_shared_frame_unsafe_counts"], {"proposal": 1, "candidate": 1})

    def test_same_source_shared_error_keeps_blank_offset_and_absent_candidate(self):
        small, large = (self._analysis_record(
            task, source_sha256="a" * 64, role="challenge", decision="needs_review",
            candidate=candidate, proposal="unsafe", unsafe_auto=False, physical_frame_id="B1|B2",
        ) for task, candidate in (("short", "unsafe"), ("long", "not_available")))
        large.update(count=2, reference_frame_ordinals={"B1|B2": 2})
        small["frame_proposal_geometry_diagnostics"][0].update(
            expansion_px_by_side={"sequence_start": -1.5, "cross_low": None})
        larger_frame = large["frame_proposal_geometry_diagnostics"][0]
        larger_frame.update(frame_index=2, expansion_px_by_side={"sequence_start": -1.25, "cross_low": 3.0})
        variant, = gold_analysis._count_variant_diagnostics((large, small))
        self.assertFalse(variant["proposal_safety_mismatch"])
        self.assertFalse(variant["candidate_safety_mismatch"])
        shared, = variant["shared_frames"]
        self.assertEqual(shared["proposal_unsafe_task_ids"], ["short", "long"])
        self.assertEqual(shared["candidate_unsafe_task_ids"], ["short"])
        self.assertEqual(shared["tasks"]["long"]["ordinal_offset"], 1)
        self.assertIsNone(shared["tasks"]["long"]["candidate"])
        self.assertEqual(shared["proposal_expansion_spread_px"], {"sequence_start": 0.25})
        for wrong in (dict(larger_frame, frame_index=1), dict(larger_frame, physical_frame_id="other")):
            large["frame_proposal_geometry_diagnostics"] = [wrong]
            with self.assertRaisesRegex(ValueError, "unique reference ordinal"):
                gold_analysis._count_variant_diagnostics((small, large))
        large["frame_proposal_geometry_diagnostics"] = [larger_frame, larger_frame]
        with self.assertRaisesRegex(ValueError, "unique reference ordinal"):
            gold_analysis._count_variant_diagnostics((small, large))

    def test_summary_separates_unsafe_auto_from_review_candidate(self) -> None:
        shared_sha = "a" * 64
        records = (
            self._analysis_record(
                "auto",
                source_sha256=shared_sha,
                role="nominal",
                decision="approved_auto",
                candidate="unsafe",
                unsafe_auto=True,
                physical_frame_id="B1|B2",
            ),
            self._analysis_record(
                "review",
                source_sha256=shared_sha,
                role="challenge",
                decision="needs_review",
                candidate="safe",
                unsafe_auto=False,
                physical_frame_id="B1|B2",
            ),
        )
        summary = _summary(records, {"fixture": True})

        self.assertEqual(summary["unsafe_approved_auto_count"], 1)
        self.assertTrue(summary["development_diagnostic_complete"])
        self.assertFalse(summary["release_analysis_identity_ready"])
        self.assertFalse(summary["release_detection_gate_ready"])
        self.assertEqual(
            summary["result_disposition"],
            "development_only_not_release_ready",
        )
        self.assertEqual(
            summary["unsafe_approved_auto_diagnostics"][0]["sample_id"],
            "auto",
        )
        self.assertEqual(
            summary["unsafe_approved_auto_diagnostics"][0][
                "unsafe_frame_diagnostics"
            ][0]["inward_failure_sides"],
            ["sequence_start"],
        )
        self.assertEqual(summary["safe_approved_auto_count"], 0)
        self.assertEqual(
            summary["proposal_geometry_conformance_counts"],
            {"safe": 1, "unsafe": 1},
        )
        self.assertEqual(
            summary["review_candidate_conformance_counts"],
            {"safe": 1},
        )
        self.assertEqual(
            summary["proposal_candidate_conformance_matrix"],
            {"safe": {"safe": 1}, "unsafe": {"unsafe": 1}},
        )
        self.assertEqual(
            summary["proposal_runtime_budget_matrix"],
            {"safe": {"not_evaluated": 1}, "unsafe": {"not_evaluated": 1}},
        )
        self.assertEqual(
            summary["count_variant_candidate_safety_mismatch_count"],
            1,
        )

    def test_release_gate_requires_qualified_proposal_coverage_for_challenge_tasks(
        self,
    ) -> None:
        identity = {
            "detector_paths_match_head": True,
            "comparator_paths_match_head": True,
        }
        nominal = self._analysis_record(
            "nominal",
            source_sha256="n" * 64,
            role="nominal",
            decision="approved_auto",
            candidate="safe",
            unsafe_auto=False,
            physical_frame_id="B1|B2",
        )
        for label, proposal, budget_failed in (
            ("without-proposal", "not_available", False),
            ("unsafe-proposal", "unsafe", False),
            ("failed-budget", "safe", True),
        ):
            challenge = self._analysis_record(
                f"challenge-{label}",
                source_sha256=f"{label[0]}" * 64,
                role="challenge",
                decision="needs_review",
                candidate="not_available",
                proposal=proposal,
                unsafe_auto=False,
                physical_frame_id="B1|B2",
            )
            if budget_failed:
                retained = challenge["retained_placement_gold_labels"][0]
                retained["direct_use_budget_assessments"][0]["state"] = "contradicted"
                retained["budget_state"] = "failed"
            with self.subTest(label=label), patch.object(
                gold_analysis,
                "_physical_prior_calibration_failures",
                return_value=(),
            ):
                summary = _summary((nominal, challenge), identity)
            self.assertFalse(summary["qualifying_proposal_coverage_complete"])
            self.assertEqual(
                summary["qualifying_proposal_missing_task_ids"],
                [challenge["sample_id"]],
            )
            self.assertFalse(summary["release_detection_gate_ready"])

    def test_release_gate_accepts_review_challenge_with_complete_safe_budget_proposal(
        self,
    ) -> None:
        identity = {
            "detector_paths_match_head": True,
            "comparator_paths_match_head": True,
        }
        nominal = self._analysis_record(
            "nominal",
            source_sha256="n" * 64,
            role="nominal",
            decision="approved_auto",
            candidate="safe",
            unsafe_auto=False,
            physical_frame_id="B1|B2",
        )
        challenge = self._analysis_record(
            "challenge",
            source_sha256="c" * 64,
            role="challenge",
            decision="needs_review",
            candidate="not_available",
            proposal="safe",
            unsafe_auto=False,
            physical_frame_id="B1|B2",
        )
        with patch.object(
            gold_analysis,
            "_physical_prior_calibration_failures",
            return_value=(),
        ):
            summary = _summary((nominal, challenge), identity)

        self.assertTrue(summary["qualifying_proposal_coverage_complete"])
        self.assertEqual(summary["qualifying_proposal_missing_task_ids"], [])
        self.assertEqual(summary["qualifying_proposal_covered_task_count"], 2)
        self.assertEqual(
            summary["retained_placement_gold"]["safe_and_budget_passed"]["task_ids"],
            ["challenge", "nominal"],
        )
        self.assertTrue(summary["release_detection_gate_ready"])
        self.assertEqual(summary["decision_status_counts"]["needs_review"], 1)

        failed = deepcopy(challenge)
        failed["decision_status"] = None
        with patch.object(gold_analysis, "_physical_prior_calibration_failures", return_value=()):
            failed_summary = _summary((nominal, failed), identity)
        self.assertEqual(failed_summary["analysis_error_count"], 1)
        self.assertFalse(failed_summary["qualifying_proposal_coverage_complete"])
        self.assertEqual(failed_summary["qualifying_proposal_missing_task_ids"], ["challenge"])
        self.assertFalse(failed_summary["release_detection_gate_ready"])

    def test_ratio_height_authority_diagnostic_keeps_consumption_and_blocking_distinct(self) -> None:
        records = []
        for index, blocking in enumerate((False, True)):
            record = self._analysis_record(
                f"ratio-budget-{index}", source_sha256=str(index) * 64,
                role="nominal", decision="needs_review", candidate="not_available",
                proposal="safe", unsafe_auto=False, physical_frame_id="B1|B2",
            )
            record["runtime_ratio_height_authorities"] = [{
                "lane_id": "lane:0",
                "state": "contradicted",
                "failure_kind": "aperture_aspect_ratio_physical_prior_conflict",
                "blocks_cross_resolution": blocking,
                "consumed_for_cross_inference": False,
            }]
            records.append(record)

        summary = _summary(records, {"fixture": True})

        self.assertEqual(summary["proposal_runtime_budget_matrix"], {
            "safe": {"not_evaluated": 2},
        })
        self.assertEqual(
            [item["blocks_cross_resolution"] for item in summary["ratio_height_authority_diagnostics"]],
            [False, True],
        )

    def test_budget_assessment_failure_is_not_an_unevaluated_gate_block(self) -> None:
        record = self._analysis_record(
            "budget-stage", source_sha256="e" * 64, role="nominal",
            decision="needs_review", proposal="unsafe", candidate="not_available",
            unsafe_auto=False, physical_frame_id="B1|B2",
        )
        record["runtime_budget_assessments"] = [{"state": "contradicted"}]
        record["runtime_budget_state"] = "failed"

        summary = _summary((record,), {"fixture": True})

        self.assertEqual(summary["proposal_runtime_budget_matrix"], {"unsafe": {"failed": 1}})
        self.assertEqual(summary["proposal_runtime_budget_gate_matrix"], {
            "unsafe": {"not_evaluated": 1},
        })

    def test_budget_receipt_cannot_claim_pass_without_assessments(self) -> None:
        record = self._analysis_record(
            "false-budget-pass", source_sha256="f" * 64, role="nominal",
            decision="needs_review", proposal="safe", candidate="not_available",
            unsafe_auto=False, physical_frame_id="B1|B2",
        )
        record["runtime_budget_state"] = "passed"

        with self.assertRaisesRegex(ValueError, "disagrees with its assessment receipt"):
            _summary((record,), {"fixture": True})

    def test_summary_exposes_a_safe_proposal_withheld_by_eligibility(self) -> None:
        record = self._analysis_record(
            "withheld",
            source_sha256="c" * 64,
            role="nominal",
            decision="needs_review",
            proposal="safe",
            candidate="not_available",
            unsafe_auto=False,
            physical_frame_id="B1|B2",
        )

        summary = _summary((record,), {"fixture": True})

        self.assertEqual(
            summary["runtime_pipeline_outcome_counts"],
            {"proposal_generated_eligibility_withheld": 1},
        )
        self.assertEqual(
            summary["proposal_candidate_conformance_matrix"],
            {"safe": {"not_available": 1}},
        )
        self.assertEqual(
            summary["proposal_generation_failure_gap_counts"],
            {"None": 1},
        )
        self.assertEqual(summary["unsafe_approved_auto_diagnostics"], [])
        self.assertEqual(summary["physical_prior_validation"]["source_count"], 1)
        self.assertEqual(
            summary["physical_prior_validation"]["formats"]["135"][
                "aperture_aspect_ratio_calibration"
            ]["eligible_source_count"],
            1,
        )
        self.assertEqual(
            summary["physical_prior_validation"]["formats"]["135"][
                "holder_normalized_frame_width_mm"
            ]["measurement_count"],
            1,
        )

    def test_retained_summary_keeps_runner_when_primary_has_no_placement(
        self,
    ) -> None:
        record = self._analysis_record(
            "runner-only",
            source_sha256="c" * 64,
            role="nominal",
            decision="needs_review",
            proposal="safe",
            candidate="not_available",
            unsafe_auto=False,
            physical_frame_id="B1|B2",
        )
        record["proposal_generation_state"] = "unavailable"
        record["proposal_geometry_conformance"] = "not_available"
        record["retained_placement_gold_labels"][0]["role"] = "runner"

        summary = _retained_placement_summary((record,))

        self.assertEqual(summary["task_set_state_counts"], {"one_safe": 1})
        self.assertEqual(summary["placement_label_counts"], {"safe": 1})
        self.assertEqual(summary["at_least_one_safe_task_count"], 1)
        record["retained_placement_gold_labels"] *= 2
        with self.assertRaisesRegex(ValueError, "invalid retained placement identities"):
            _retained_placement_summary((record,))

    def test_raw_budget_cannot_replace_missing_or_incomplete_composition(self):
        original = self._analysis_record(
            "composition", source_sha256="a" * 64, role="challenge", decision="needs_review",
            proposal="safe", candidate="not_available", unsafe_auto=False, physical_frame_id="B1|B2",
        )
        for mutate in (
            lambda row: row.pop("composition_supported"),
            lambda row: row.update(composition_supported=None),
            lambda row: row.update(composition_supported=1),
            lambda row: row["output_footprints"][0]["member_budgets"].clear(),
            lambda row: row["output_footprints"][0]["joint_spans_px"].__setitem__(0, 1.),
            lambda row: row.update(composition_inferred_cycle_px=1e9),
        ):
            record = deepcopy(original)
            mutate(record["retained_placement_gold_labels"][0])
            with self.assertRaisesRegex(ValueError, "composition"):
                _retained_placement_summary((record,))

    def test_safe_budget_coverage_requires_both_conditions_on_the_same_proposal(self) -> None:
        record = self._analysis_record(
            "mixed", source_sha256="a" * 64, role="challenge", decision="needs_review",
            proposal="safe", candidate="not_available", unsafe_auto=False, physical_frame_id="B1|B2",
        )
        safe = record["retained_placement_gold_labels"][0]
        unsafe = deepcopy(safe)
        unsafe.update(placement_id="placement:runner",role="runner",
                      geometry_conformance="unsafe",geometry_failure="synthetic unsafe")
        unsafe["acceptability_features"]["placement_id"] = unsafe["placement_id"]
        safe["direct_use_budget_assessments"][0]["state"] = "contradicted"
        safe["budget_state"] = "failed"
        record["retained_placement_gold_labels"].append(unsafe)
        summary = _retained_placement_summary((record,))
        self.assertEqual(summary["at_least_one_safe_task_count"],1)
        self.assertEqual(summary["safe_and_budget_passed"],{
            "task_count":0,"task_ids":[],"source_count":0,"by_cohort_role":{},
        })
        with patch.object(gold_analysis, "_physical_prior_calibration_failures", return_value=()):
            gated = _summary((record,), {
                "detector_paths_match_head": True, "comparator_paths_match_head": True,
            })
        self.assertFalse(gated["qualifying_proposal_coverage_complete"])
        self.assertEqual(gated["qualifying_proposal_missing_task_ids"], ["mixed"])
        self.assertFalse(gated["release_detection_gate_ready"])

    def test_safe_budget_coverage_counts_tasks_and_sources_separately_from_placements(self) -> None:
        first = self._analysis_record(
            "first", source_sha256="b" * 64, role="nominal", decision="needs_review",
            proposal="safe", candidate="not_available", unsafe_auto=False, physical_frame_id="B1|B2",
        )
        runner = deepcopy(first["retained_placement_gold_labels"][0])
        runner.update(placement_id="placement:runner",role="runner")
        runner["acceptability_features"]["placement_id"] = runner["placement_id"]
        first["retained_placement_gold_labels"].append(runner)
        second = deepcopy(first)
        second.update(sample_id="second",cohort_role="challenge")
        approved = deepcopy(first)
        approved.update(sample_id="approved",source_sha256="c" * 64,decision_status="approved_auto")
        covered = _retained_placement_summary((first,second,approved))["safe_and_budget_passed"]
        self.assertEqual(covered,{
            "task_count":3,"task_ids":["approved","first","second"],"source_count":2,
            "by_cohort_role":{
                "challenge":{"task_count":1,"source_count":1,
                    "decision_status_counts":{"needs_review":1},"needs_review_task_ids":["second"]},
                "nominal":{"task_count":2,"source_count":2,
                    "decision_status_counts":{"approved_auto":1,"needs_review":1},
                    "needs_review_task_ids":["first"]},
            },
        })

    def test_native_endpoint_labels_are_independent_and_optional(self) -> None:
        gold = {"count": 1, "confirmed_geometry": {"slots": []}}
        primary = typed_read_model(retained_proposal_fixture("placement:primary"))
        native = typed_read_model(retained_proposal_fixture("placement:native"))
        lane = {
            "placement_proposal": primary,
            "alternative_placement_proposals": [],
            "conditional_proposal_placement_id": None,
            "independent_phase_review": None,
            "common_h_output": None,
            "source_native_size_review": None,
            "fixed_window_center_review": None,
        }

        def diagnostic(_record, proposal):
            safe = proposal["placement_id"] == "placement:native"
            return {"geometry_conformance": "safe" if safe else "unsafe",
                    "geometry_failure": None if safe else "unsafe",
                    "frame_diagnostics": []}

        with patch("tools.regression.gold_analysis.placement_proposal_gold_diagnostics",
                   side_effect=diagnostic):
            self.assertEqual([item["role"] for item in
                              _retained_placement_gold_labels(gold, lane)], ["primary"])
            lane["independent_phase_review"] = {"scope": "review_only", "reviews": [
                {"kind": "native_endpoint", "cross_choice": "best", "proposal": native}]}
            labels = _retained_placement_gold_labels(gold, lane)
            self.assertEqual([item["role"] for item in labels], ["primary", "native_endpoint"])
            self.assertEqual([item["geometry_conformance"] for item in labels], ["unsafe", "safe"])
            self.assertIs(lane["placement_proposal"], primary)
            self.assertEqual(lane["alternative_placement_proposals"], [])
            lane["independent_phase_review"]["scope"] = "automatic_output"
            with self.assertRaisesRegex(ValueError, "review-only"):
                _retained_placement_gold_labels(gold, lane)

    def test_independent_phase_summary_preserves_order_and_each_class_bound(self) -> None:
        record = self._analysis_record(
            "native-only-safe", source_sha256="c" * 64, role="nominal",
            decision="needs_review", proposal="unsafe", candidate="not_available",
            unsafe_auto=False, physical_frame_id="B1|B2",
        )
        original = record["retained_placement_gold_labels"][0]

        def label(role):
            item = deepcopy(original)
            item["placement_id"] = f"placement:{role}"
            item["role"] = role
            item["acceptability_features"]["placement_id"] = item["placement_id"]
            if role == "native_endpoint":
                item["geometry_conformance"] = "safe"
                item["geometry_failure"] = None
            return item

        roles = ["primary", "runner", "conditional", "native_endpoint"]
        record["retained_placement_gold_labels"] = [label(role) for role in roles]
        summary = _retained_placement_summary((record,))
        self.assertEqual(summary["task_set_state_counts"], {"one_safe": 1})
        self.assertEqual(summary["placement_label_counts"], {"safe": 1, "unsafe": 3})
        self.assertEqual(summary["at_least_one_safe_task_count"], 1)
        self.assertEqual(record["proposal_geometry_conformance"], "unsafe")

        four_native = [label("native_endpoint") for _ in range(4)]
        for index, item in enumerate(four_native):
            item["placement_id"] += f":{index}"
            item["acceptability_features"]["placement_id"] = item["placement_id"]
        record["retained_placement_gold_labels"] = [label(role) for role in roles[:3]] + four_native
        self.assertEqual(_retained_placement_summary((record,))["placement_label_counts"],
                         {"safe": 4, "unsafe": 3})

        all_roles = roles[:3] + ["native_endpoint"] * 12 + ["source_clipped_terminal"] * 6 + ["intrinsic_refit"] * 12
        record["retained_placement_gold_labels"] = [label(role) for role in all_roles]
        for index, item in enumerate(record["retained_placement_gold_labels"]):
            item["placement_id"] += f":{index}"
            item["acceptability_features"]["placement_id"] = item["placement_id"]
        self.assertEqual(_retained_placement_summary((record,))["placement_label_counts"],
                         {"safe": 12, "unsafe": 21})

        spare_roles = (
            roles[:3] + ["native_endpoint"] * 12 + ["source_clipped_terminal"] * 6
            + ["intrinsic_refit"] * 10 + ["projection_input"] * 2
        )
        record["retained_placement_gold_labels"] = [label(role) for role in spare_roles]
        for index, item in enumerate(record["retained_placement_gold_labels"]):
            item["placement_id"] += f":{index}"
            item["acceptability_features"]["placement_id"] = item["placement_id"]
        self.assertEqual(_retained_placement_summary((record,))["placement_label_counts"],
                         {"safe": 12, "unsafe": 21})

        for invalid_roles in (
            ["primary", "native_endpoint", "runner"],
            ["primary", "runner", "runner"],
            ["native_endpoint", "conditional"],
            [*roles, *["native_endpoint"] * 12],
            ["source_clipped_terminal"] * 7,
            ["intrinsic_refit"] * 13,
            ["source_clipped_terminal", "native_endpoint"],
            ["intrinsic_refit", "source_clipped_terminal"],
            ["projection_input"] * 3,
            ["projection_input", "intrinsic_refit"],
            ["independent_cross_runner", "projection_input"],
            ["independent_cross_runner"] * 2,
            # Unused canonical slots cannot enlarge the independent total.
            ["native_endpoint"] * 12 + ["source_clipped_terminal"] * 6
            + ["intrinsic_refit"] * 12 + ["projection_input"],
            ["native_endpoint"] * 12 + ["source_clipped_terminal"] * 6
            + ["intrinsic_refit"] * 12 + ["independent_cross_runner"],
            ["primary", "unknown_phase_kind"],
            ["primary", "cross_runner"],
        ):
            record["retained_placement_gold_labels"] = [label(role) for role in invalid_roles]
            # Give repeated roles distinct IDs so role/order validation is exercised.
            for index, item in enumerate(record["retained_placement_gold_labels"]):
                item["placement_id"] += f":{index}"
                item["acceptability_features"]["placement_id"] = item["placement_id"]
            with self.subTest(roles=invalid_roles), self.assertRaisesRegex(
                    ValueError, "invalid retained placement identities"):
                _retained_placement_summary((record,))

        record["retained_placement_gold_labels"] = [label("native_endpoint")]
        self.assertEqual(_retained_placement_summary((record,))["at_least_one_safe_task_count"], 1)
        record["retained_placement_gold_labels"][0]["output_footprints"] = []
        with self.assertRaisesRegex(ValueError, "invalid retained placement gold label"):
            _retained_placement_summary((record,))

    def test_cross_runner_label_is_retained_between_runner_and_conditional(self) -> None:
        record = self._analysis_record(
            "cross-runner", source_sha256="e" * 64, role="nominal",
            decision="needs_review", proposal="unsafe", candidate="not_available",
            unsafe_auto=False, physical_frame_id="B1|B2",
        )
        original = record["retained_placement_gold_labels"][0]

        def label(role: str, index: int) -> dict[str, object]:
            item = deepcopy(original)
            item["placement_id"] = f"placement:{role}:{index}"
            item["role"] = role
            item["acceptability_features"]["placement_id"] = item["placement_id"]
            return item

        record["retained_placement_gold_labels"] = [
            label("primary", 0), label("runner", 1),
            label("cross_runner", 2), label("conditional", 3),
        ]
        summary = _retained_placement_summary((record,))
        self.assertEqual(summary["placement_label_counts"], {"unsafe": 4})

        record["retained_placement_gold_labels"] = [
            label("primary", 0), label("cross_runner", 1), label("runner", 2),
        ]
        with self.assertRaisesRegex(ValueError, "invalid retained placement identities"):
            _retained_placement_summary((record,))

    def test_release_readiness_requires_current_calibration_provenance(
        self,
    ) -> None:
        record = self._analysis_record(
            "safe-auto",
            source_sha256="d" * 64,
            role="nominal",
            decision="approved_auto",
            candidate="safe",
            unsafe_auto=False,
            physical_frame_id="B1|B2",
        )

        summary = _summary((record,), {"fixture": True})

        self.assertFalse(summary["physical_prior_calibration_ready"])
        self.assertTrue(summary["physical_prior_calibration_failures"])
        self.assertFalse(summary["release_detection_gate_ready"])

    def test_physical_summary_separates_within_and_between_source_variation(
        self,
    ) -> None:
        summary = _source_variation_summary(
            (
                {"values": [35.9, 36.0, 36.1]},
                {"values": [36.8, 36.9, 37.0]},
            ),
            "values",
        )

        self.assertEqual(summary["measurement_count"], 6)
        self.assertEqual(summary["source_count"], 2)
        self.assertEqual(summary["multi_measurement_source_count"], 2)
        self.assertGreater(
            summary["between_source_relative_std"],
            summary["pooled_within_source_relative_rms"],
        )
        self.assertGreater(summary["between_to_within_ratio"], 1.0)

    def test_mixed_axis_guard_fit_keeps_one_shared_physical_formula(self) -> None:
        floor, ratio, _score = _fit_mixed_axis_guard(
            (
                (18.0, 0.9213557897170552),
                (36.0, 0.6425946864386389),
                (56.0, 1.2681724501607903),
                (70.0, 1.677706763109518),
            )
        )

        self.assertAlmostEqual(floor, 0.9213557897170552)
        self.assertAlmostEqual(ratio, 0.023967239472993115)
        self.assertAlmostEqual(_round_outward(floor, 0.05), 0.95)
        self.assertAlmostEqual(_round_outward(ratio, 0.001), 0.024)

    def test_axis_guard_uses_source_centers_and_keeps_single_frame_sources(
        self,
    ) -> None:
        calibration = _axis_guard_calibration(
            (
                {
                    "sample_id": "half-single",
                    "format_id": "half",
                    "holder_normalized_frame_width_estimates_mm": [17.0],
                },
                {
                    "sample_id": "135-multiple",
                    "format_id": "135",
                    "holder_normalized_frame_width_estimates_mm": [36.4, 36.6],
                },
            ),
            axis="width",
        )

        self.assertEqual(calibration["source_count"], 2)
        self.assertEqual(calibration["frame_count"], 3)
        groups = {
            item["nominal_axis_mm"]: item
            for item in calibration["nominal_groups"]
        }
        self.assertEqual(
            groups[18.0]["q95_source_center_deviation_mm"],
            1.0,
        )
        self.assertAlmostEqual(
            groups[36.0]["q95_source_center_deviation_mm"],
            0.5,
        )

    def test_nominal_pitch_calibration_is_source_level_and_reproducible(
        self,
    ) -> None:
        configured = format_spec("135").nominal_pitch_calibration
        assert configured is not None
        centers = [37.9] * 44
        centers[0] = 37.69292831335652
        centers[-1] = 38.18633241598057
        diagnostics = tuple(
            {
                "sample_id": f"S{index:03d}",
                "cohort_role": "nominal",
                "holder_normalized_pitch_estimates_mm": [
                    center
                ]
                * (5 if index <= 22 else 4),
            }
            for index, center in enumerate(centers, start=1)
        ) + (
            {
                "sample_id": "challenge",
                "cohort_role": "challenge",
                "holder_normalized_pitch_estimates_mm": [20.0, 60.0],
            },
        )

        calibration = _nominal_pitch_calibration(
            "135",
            diagnostics,
            cohort_sha256=configured.development_gold_cohort_sha256,
        )

        self.assertEqual(calibration["eligible_source_count"], 44)
        self.assertEqual(calibration["eligible_measurement_count"], 198)
        self.assertEqual(
            calibration["derived_outward_interval_mm"],
            {"minimum": 37.65, "maximum": 38.2},
        )
        self.assertTrue(calibration["configured_matches_calibration"])

    def _canonical_enclosing_calibration_lane(self):
        cross = {
            "boundary_use": "enclosing_support_pair",
            "top_canonical_px": 0.0,
            "bottom_canonical_px": 2473.687356971089,
            "enclosing_support_pair": {
                "reference_trace_px": 4949.0,
                "top_canonical_px": 0.0,
                "bottom_canonical_px": 2.0 * 1382.6172078604454,
            },
        }
        sequence = {"template_id": "canonical-phase"}
        placement = {
            "placement_id": "native-canonical",
            "photo_frame_measurement_scope": None,
            "cross_fit": deepcopy(cross),
            "sequence_fit": deepcopy(sequence),
        }
        return deepcopy(self.records["S070"]["confirmed_geometry"]), {
            "cross_competition": {
                "status": "resolved",
                "winner_basis": "unique_enclosing_support",
                "runner_up": None,
                "best": cross,
            },
            "phase_competition": {"status": "resolved", "best": sequence},
            "placement_competition": {
                "placements": [placement],
                "selected_placement_id": placement["placement_id"],
            },
        }

    def test_enclosing_center_observation_survives_common_output_selection(self):
        geometry, lane = self._canonical_enclosing_calibration_lane()
        native = enclosing_support_aperture_center_observation(geometry, lane)
        self.assertIsNotNone(native)
        self.assertEqual(native["center_offset_ratio"], -0.002498000552055282)
        lane["placement_competition"]["selected_placement_id"] = "common-output"
        # Deliberately different output size and center: neither is metrology.
        lane["common_h_output"] = {
            "placement_id": "common-output",
            "fixed_height_px": 9000.0,
            "support_midpoint_px": 9999.0,
        }
        self.assertEqual(
            enclosing_support_aperture_center_observation(geometry, lane), native
        )
        lane["placement_competition"]["selected_placement_id"] = None
        self.assertEqual(
            enclosing_support_aperture_center_observation(geometry, lane), native
        )

    def test_enclosing_center_observation_requires_original_unique_cross(self):
        for field, value in (
            ("status", "unresolved"),
            ("winner_basis", "direct_pair"),
            ("runner_up", {"boundary_use": "enclosing_support_pair"}),
            ("best", None),
        ):
            with self.subTest(field=field):
                geometry, lane = self._canonical_enclosing_calibration_lane()
                lane["cross_competition"][field] = value
                self.assertIsNone(
                    enclosing_support_aperture_center_observation(geometry, lane)
                )
        geometry, lane = self._canonical_enclosing_calibration_lane()
        lane["cross_competition"]["best"]["boundary_use"] = "aperture_pair"
        self.assertIsNone(
            enclosing_support_aperture_center_observation(geometry, lane)
        )

    def test_enclosing_center_observation_requires_resolved_native_phase(self):
        geometry, lane = self._canonical_enclosing_calibration_lane()
        lane["phase_competition"]["status"] = "ambiguous"
        self.assertIsNone(
            enclosing_support_aperture_center_observation(geometry, lane)
        )

    def test_enclosing_center_observation_rejects_scoped_or_other_native(self):
        for change in ("scope", "cross", "sequence", "missing_sequence"):
            with self.subTest(change=change):
                geometry, lane = self._canonical_enclosing_calibration_lane()
                placement = lane["placement_competition"]["placements"][0]
                if change == "scope":
                    placement["photo_frame_measurement_scope"] = {"ordinal": 1}
                elif change == "cross":
                    placement["cross_fit"]["top_canonical_px"] = 1.0
                elif change == "sequence":
                    placement["sequence_fit"]["template_id"] = "other-phase"
                else:
                    lane["phase_competition"]["best"] = None
                self.assertIsNone(
                    enclosing_support_aperture_center_observation(geometry, lane)
                )

    def test_enclosing_center_observation_rejects_duplicate_native_identity(self):
        geometry, lane = self._canonical_enclosing_calibration_lane()
        placements = lane["placement_competition"]["placements"]
        duplicate = deepcopy(placements[0])
        duplicate["placement_id"] = "other-native-id"
        placements.append(duplicate)
        with self.assertRaisesRegex(ValueError, "calibration placement is not unique"):
            enclosing_support_aperture_center_observation(geometry, lane)

    def test_enclosing_center_observation_requires_directly_visible_gold(self):
        geometry, lane = self._canonical_enclosing_calibration_lane()
        geometry["shared_edges"][0]["review_basis"] = "unresolved"
        self.assertIsNone(
            enclosing_support_aperture_center_observation(geometry, lane)
        )

    def test_enclosing_center_observation_rejects_missing_native_support(self):
        geometry, lane = self._canonical_enclosing_calibration_lane()
        lane["cross_competition"]["best"]["enclosing_support_pair"] = None
        lane["placement_competition"]["placements"][0]["cross_fit"] = deepcopy(
            lane["cross_competition"]["best"]
        )
        with self.assertRaisesRegex(ValueError, "calibration lost its support pair"):
            enclosing_support_aperture_center_observation(geometry, lane)

    def test_enclosing_support_center_calibration_is_source_bound(
        self,
    ) -> None:
        configured = ENCLOSING_SUPPORT_APERTURE_CALIBRATION_SPEC
        ratios = [-0.008894822743034225, 0.006143972364182875] + [
            0.0
        ] * 18
        records = tuple(
            {
                "sample_id": f"S{index:03d}",
                "source_sha256": f"{index:064x}",
                "format_id": "135",
                "count": 6,
                "enclosing_support_aperture_center_observation": {
                    "eligibility_revision": configured.eligibility_revision,
                    "center_offset_ratio": ratio,
                },
            }
            for index, ratio in enumerate(ratios, start=1)
        )

        unregistered = _enclosing_support_aperture_center_calibration(
            records,
            cohort_sha256=configured.development_gold_cohort_sha256,
        )
        current = replace(
            configured,
            development_observation_set_sha256=unregistered[
                "actual_observation_set_sha256"
            ],
            development_source_count=20,
            development_task_count=20,
            minimum_center_offset_ratio=-0.009,
            maximum_center_offset_ratio=0.007,
        )
        with patch(
            "tools.regression.gold_analysis."
            "ENCLOSING_SUPPORT_APERTURE_CALIBRATION_SPEC",
            current,
        ):
            calibration = _enclosing_support_aperture_center_calibration(
                records,
                cohort_sha256=current.development_gold_cohort_sha256,
            )

        self.assertAlmostEqual(
            _round_outward_lower(ratios[0], 0.001),
            -0.009,
        )
        self.assertEqual(calibration["eligible_source_count"], 20)
        self.assertEqual(calibration["eligible_task_count"], 20)
        self.assertEqual(
            calibration["actual_observation_set_sha256"],
            calibration["registered_observation_set_sha256"],
        )
        self.assertAlmostEqual(
            calibration["derived_outward_interval"]["minimum"],
            -0.009,
        )
        self.assertAlmostEqual(
            calibration["derived_outward_interval"]["maximum"],
            0.007,
        )
        self.assertTrue(calibration["configured_matches_calibration"])

    def test_analysis_artifact_binds_comparator_and_reaggregates(self) -> None:
        identity = _analysis_identity()
        self.assertEqual(len(identity["comparator_source_manifest_sha256"]), 64)
        self.assertIn("comparator_paths_match_head", identity)
        record = self._analysis_record(
            "single",
            source_sha256="b" * 64,
            role="challenge",
            decision="needs_review",
            candidate="not_available",
            unsafe_auto=False,
            physical_frame_id="B1|B2",
        )
        record["frame_candidate_geometry_diagnostics"] = []
        summary = _summary((record,), identity)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "gold_analysis_records.jsonl").write_text(
                json.dumps(record, separators=(",", ":")) + "\n",
                encoding="utf-8",
            )
            (root / "gold_analysis_summary.json").write_text(
                json.dumps(summary) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(
                validate_gold_analysis_artifacts(root),
                summary,
            )
            for old_record, old_summary in (
                    ("x5crop_development_gold_analysis_record_v44", summary["summary_schema"]),
                    (record["record_schema"], "x5crop_development_gold_analysis_summary_v46")):
                (root / "gold_analysis_records.jsonl").write_text(
                    json.dumps({**record, "record_schema": old_record}) + "\n", encoding="utf-8")
                (root / "gold_analysis_summary.json").write_text(
                    json.dumps({**summary, "summary_schema": old_summary}) + "\n", encoding="utf-8")
                with self.subTest(old_record=old_record, old_summary=old_summary), self.assertRaisesRegex(
                        ValueError, "artifact is invalid"):
                    validate_gold_analysis_artifacts(root)
            (root / "gold_analysis_records.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
            summary["retained_placement_gold"]["at_least_one_safe_task_count"] = 1
            (root / "gold_analysis_summary.json").write_text(
                json.dumps(summary) + "\n", encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "artifact is invalid"):
                validate_gold_analysis_artifacts(root)

    def test_comparator_identity_binds_each_extracted_validation_owner(self) -> None:
        helper_paths = (
            "tools/regression/phase_output_validation.py",
            "tools/regression/photo_domain_support_validation.py",
            "tools/regression/report_sequence_validation.py",
            "tools/regression/report_value_validation.py",
            "tools/regression/source_native_size_validation.py",
            "tools/regression/independent_phase_runner_validation.py",
        )
        self.assertTrue(set(helper_paths) <= set(COMPARATOR_SOURCE_PATHS))
        with isolated_git_environment(), TemporaryDirectory() as temporary:
            root = Path(temporary)
            for relative in COMPARATOR_SOURCE_PATHS:
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("frozen comparator\n", encoding="utf-8")
            for arguments in (
                ("init", "-q"),
                ("config", "user.name", "X5 Crop Test"),
                ("config", "user.email", "test@example.invalid"),
                ("add", "."),
                ("commit", "-qm", "comparator baseline"),
            ):
                subprocess.run(
                    ("git", *arguments), cwd=root, check=True,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
            with patch.object(gold_analysis, "PROJECT_ROOT", root):
                baseline = _source_manifest_identity(COMPARATOR_SOURCE_PATHS)
                self.assertTrue(baseline["paths_match_head"])
                for relative in helper_paths:
                    with self.subTest(path=relative):
                        path = root / relative
                        original = path.read_bytes()
                        path.write_bytes(original + b"modified authority check\n")
                        changed = _source_manifest_identity(COMPARATOR_SOURCE_PATHS)
                        self.assertFalse(changed["paths_match_head"])
                        self.assertNotEqual(
                            changed["source_manifest_sha256"],
                            baseline["source_manifest_sha256"],
                        )
                        path.write_bytes(original)

    def test_release_gate_requires_the_complete_cohort(self) -> None:
        error = io.StringIO()
        with redirect_stderr(error):
            result = gold_analysis_main(
                [
                    "--output-root",
                    "/unused",
                    "--sample-id",
                    "S001",
                    "--gate",
                    "release",
                ]
            )
        self.assertEqual(result, 2)
        self.assertIn("complete cohort", error.getvalue())

    def test_release_gate_blocks_an_unready_development_result(self) -> None:
        output = io.StringIO()
        error = io.StringIO()
        summary = {
            "analysis_error_count": 0,
            "release_detection_gate_ready": False,
            "unsafe_approved_auto_count": 1,
        }
        with (
            patch(
                "tools.regression.gold_analysis.run_gold_analysis",
                return_value=summary,
            ),
            redirect_stdout(output),
            redirect_stderr(error),
        ):
            result = gold_analysis_main(
                [
                    "--output-root",
                    "/unused",
                    "--gate",
                    "release",
                ]
            )
        self.assertEqual(result, 1)
        self.assertIn("DEVELOPMENT ONLY", error.getvalue())
        self.assertIn("NOT RELEASE READY", error.getvalue())
        self.assertIn("not valid for formal delivery", error.getvalue())
        self.assertIn("known unsafe approved_auto=1", error.getvalue())

    def test_release_gate_can_use_a_temporary_receipt_directory(self) -> None:
        output = io.StringIO()
        summary = {
            "analysis_error_count": 0,
            "release_detection_gate_ready": True,
        }
        with (
            patch(
                "tools.regression.gold_analysis.run_gold_analysis",
                return_value=summary,
            ) as run,
            redirect_stdout(output),
        ):
            result = gold_analysis_main(["--gate", "release"])

        self.assertEqual(result, 0)
        receipt_root = run.call_args.args[0]
        self.assertIsInstance(receipt_root, Path)
        self.assertFalse(receipt_root.exists())

    def test_requested_workers_preserve_the_release_gate(self) -> None:
        summary = {
            "analysis_error_count": 0,
            "release_detection_gate_ready": False,
            "unsafe_approved_auto_count": 0,
        }
        with (
            patch("tools.regression.gold_analysis.run_gold_analysis", return_value=summary) as run,
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            result = gold_analysis_main(["--output-root", "/unused", "--workers", "3", "--gate", "release"])
        self.assertEqual(result, 1)
        run.assert_called_once_with(Path("/unused").resolve(), sample_ids=None, workers=3)

    def test_report_mode_keeps_an_unready_development_result_observable(
        self,
    ) -> None:
        output = io.StringIO()
        error = io.StringIO()
        summary = {
            "analysis_error_count": 0,
            "release_detection_gate_ready": False,
            "unsafe_approved_auto_count": 3,
        }
        with (
            patch(
                "tools.regression.gold_analysis.run_gold_analysis",
                return_value=summary,
            ),
            redirect_stdout(output),
            redirect_stderr(error),
        ):
            result = gold_analysis_main(
                [
                    "--output-root",
                    "/unused",
                    "--gate",
                    "report",
                ]
            )
        self.assertEqual(result, 0)
        self.assertIn("DEVELOPMENT ONLY", error.getvalue())
        self.assertIn("NOT RELEASE READY", error.getvalue())
        self.assertIn("not valid for formal delivery", error.getvalue())
        self.assertIn("known unsafe approved_auto=3", error.getvalue())


if __name__ == "__main__":
    unittest.main()
