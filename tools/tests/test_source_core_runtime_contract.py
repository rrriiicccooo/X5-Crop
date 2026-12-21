from __future__ import annotations

from copy import deepcopy
from dataclasses import fields, replace
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np
import tifffile

from x5crop.app_info import REPORT_JSONL_NAME
from x5crop.configuration.registry import get_detection_configuration
from x5crop.detection.candidate.assessment.model import (
    CANDIDATE_GATE_CHECK_CODES,
)
from x5crop.detection.decision.vocabulary import (
    FINAL_REASON_NO_LEGAL_PLACEMENT,
)
from x5crop.report.identity import REPORT_SCHEMA_ID, REPORT_SCHEMA_REVISION
from tools.regression.report_sequence_validation import (
    _validate_adjacency_relations,
    _validate_direct_role_aperture_domain_authority,
    _validate_direct_role_binding_authority,
)
from tools.regression.report_validation import (
    _validate_phase_candidate_projection,
    validate_current_report_record,
)
from x5crop.run_config import RunConfig
from x5crop.runtime import app
from x5crop.runtime.invocation import PlannedSource
from x5crop.runtime.bootstrap import run_options
from x5crop.runtime.options import RuntimeOptions
from x5crop.runtime.outcome import CompletedInput, FailedInput, FailureStage
from x5crop.runtime.workflow import process_one
from x5crop.detection.photo_geometry import lane_preparation
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementField
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.observation_types import SeparatorBandMeasurementBasis
from x5crop.detection.photo_geometry.template_pitch import TemplatePitchCalibration
from x5crop.domain import Box, FiniteInterval, WorkspaceExtent
from x5crop.io.orientation import orientation_mapping
from tools.tests.photo_geometry_support import make_native_test_field
from tools.tests.template_runtime_test_support import runtime_lane, three_frame_separator_field


def _run_config(
    source: Path,
    output: Path,
    format_id: str = "135",
    requested_count: int | None = 3,
    *,
    debug_analysis: bool = False,
) -> RunConfig:
    configuration = get_detection_configuration(
        format_id,
        requested_count,
    )
    return RunConfig(
        input_path=source,
        output_dir=output,
        format_id=format_id,
        layout="horizontal",
        count_request=configuration.count_request,
        debug_analysis=debug_analysis,
        jobs=2,
        development_detail=debug_analysis,
    )


def _rgb16(pixels: np.ndarray) -> np.ndarray:
    normalized = np.asarray(pixels, dtype=np.uint16)
    return np.repeat(normalized[..., np.newaxis], 3, axis=2)


class SourceCollectionContractTest(unittest.TestCase):
    def test_source_scope_restores_thresholds_even_on_failure(self):
        with (mock.patch.object(app, "gc") as collector,
              mock.patch.object(app.threading, "active_count", return_value=1)):
            collector.get_threshold.return_value = (700, 8, 11)
            collector.isenabled.return_value = True
            with self.assertRaisesRegex(RuntimeError, "source failed"):
                with app._source_collection_scope():
                    raise RuntimeError("source failed")
            self.assertEqual(collector.set_threshold.call_args_list,
                             [mock.call(65536, 8, 11), mock.call(700, 8, 11)])
            collector.disable.assert_not_called()

    def test_source_scope_batches_only_small_positive_thresholds(self):
        with (mock.patch.object(app, "gc") as collector,
              mock.patch.object(app.threading, "active_count", return_value=1)):
            collector.isenabled.return_value = True
            collector.get_threshold.return_value = (16383, 12, 9)
            with app._source_collection_scope():
                collector.set_threshold.assert_called_once_with(65536, 12, 9)
            collector.set_threshold.assert_called_with(16383, 12, 9)
            collector.disable.assert_not_called()

    def test_source_scope_preserves_disabled_large_or_concurrent_settings(self):
        for threads, enabled, threshold in ((2, True, 700), (1, False, 700), (1, True, 0),
                                            (1, True, 16384), (1, True, 32000), (1, True, 100000)):
            with (self.subTest(threads=threads, enabled=enabled, threshold=threshold),
                  mock.patch.object(app, "gc") as collector,
                  mock.patch.object(app.threading, "active_count", return_value=threads)):
                collector.isenabled.return_value = enabled
                collector.get_threshold.return_value = (threshold, 10, 10)
                with app._source_collection_scope():
                    collector.set_threshold.assert_not_called()
                collector.set_threshold.assert_not_called()


class PhaseSourceDomainFactoryContractTest(unittest.TestCase):
    def test_factory_uses_only_the_immutable_canonical_field_extent(self) -> None:
        lane = runtime_lane()
        field = make_native_test_field(np.zeros((322, 2320), dtype=np.uint8), "horizontal")
        proof = lane_preparation._phase_source_domain(field, lane, layout="horizontal")
        self.assertIs(proof.source_extent, field.source_extent)
        self.assertEqual(proof.sampling_authority_box, lane.domain.work_box)
        self.assertEqual(proof.width_axis, BoundaryAxis.X)
        self.assertFalse(next(item for item in fields(PhotoBoundaryMeasurementField) if item.name == "source_extent").init)
        with self.assertRaises(TypeError):
            PhotoBoundaryMeasurementField(field.source_gray, "horizontal", source_rgb=field.source_rgb, source_extent=WorkspaceExtent(1, 1))
        internal_lane = replace(lane, domain=replace(lane.domain, work_box=Box(0, 0, 1000, 322)))
        internal = lane_preparation._phase_source_domain(field, internal_lane, layout="horizontal")
        self.assertIs(internal.source_extent, field.source_extent)
        self.assertEqual(internal.sampling_authority_box.right, 1000)
        for changed_lane in (
            replace(lane, domain=replace(lane.domain, source_axis_long="y")),
            replace(lane, scan_canvas=replace(lane.scan_canvas, observed_long_axis_px=1000)),
            replace(lane, scan_canvas=replace(lane.scan_canvas, axis_scales=replace(lane.scan_canvas.axis_scales, source_width_axis="y", source_height_axis="x"))),
        ):
            with self.subTest(lane=changed_lane), self.assertRaises(ValueError):
                lane_preparation._phase_source_domain(field, changed_lane, layout="horizontal")
        with self.assertRaises(ValueError):
            lane_preparation._phase_source_domain(field, lane, layout="vertical")
        with self.assertRaises(TypeError):
            lane_preparation._phase_source_domain(object(), lane, layout="horizontal")

    def test_orientation6_uses_canonical_dimensions_and_axis(self) -> None:
        mapping = orientation_mapping(6, raw_width=100, raw_height=80)
        field = make_native_test_field(np.zeros((mapping.canonical_height, mapping.canonical_width), dtype=np.uint8), "vertical")
        lane = runtime_lane()
        lane = replace(lane,
            domain=replace(lane.domain, work_box=Box(0, 0, 100, 80), source_axis_long="y"),
            scan_canvas=replace(lane.scan_canvas, observed_long_axis_px=100, observed_short_axis_px=80,
                axis_scales=replace(lane.scan_canvas.axis_scales, source_width_axis="y", source_height_axis="x")))
        proof = lane_preparation._phase_source_domain(field, lane, layout="vertical")
        self.assertEqual(proof.source_extent, WorkspaceExtent(80, 100))
        self.assertEqual(proof.sampling_authority_box, Box(0, 0, 80, 100))
        self.assertEqual(proof.width_axis, BoundaryAxis.Y)

    def test_three_preparation_fits_and_registered_input_share_one_proof(self) -> None:
        field = three_frame_separator_field()
        lane = runtime_lane()
        configuration = get_detection_configuration("135", 3)

        def unclosed_hypothesis(compiled, _phase, _edges, bands, **_kwargs):
            band_ids = tuple(band.observation_id for band in bands
                             if band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE)
            self.assertEqual(len(band_ids), 2)
            return TemplatePitchCalibration(compiled, None, FiniteInterval.exact(100.0),
                band_ids, (), 0, False)

        with (
            mock.patch.object(lane_preparation, "fit_template_phase", wraps=lane_preparation.fit_template_phase) as fits,
            mock.patch.object(lane_preparation, "calibrate_template_source_pitch", side_effect=unclosed_hypothesis),
            mock.patch.object(lane_preparation, "close_separator_phase_hypothesis", return_value=None),
            mock.patch.object(lane_preparation, "resolve_separator_pitch_hypothesis", side_effect=lambda value, *_args, **_kwargs: value),
        ):
            prepared = lane_preparation.prepare_template_lane(field, lane, layout="horizontal",
                output_slot_count=3, measurement_slot_count=6, configuration=configuration)
        self.assertEqual(fits.call_count, 3)
        proof = prepared.phase_input.source_domain
        self.assertIsNotNone(proof)
        self.assertTrue(all(call.kwargs["source_domain"] is proof for call in fits.call_args_list))


class SourceCoordinateRuntimeContractTest(unittest.TestCase):
    def test_report_accepts_numeric_epsilon_in_measured_separator(self) -> None:
        relations = [
            {
                "relation_ordinal": 1,
                "kind": "nominal",
                "delta_interval_px": {"minimum": 0.0, "maximum": 0.0},
                "canonical_delta_px": 0.0,
                "separator_band_observation_id": None,
                "end_edge_observation_id": None,
                "next_start_edge_observation_id": None,
                "signed_gap_interval_px": None,
                "canonical_signed_gap_px": None,
            },
            {
                "relation_ordinal": 2,
                "kind": "wide",
                "delta_interval_px": {"minimum": 0.0, "maximum": 2.0},
                "canonical_delta_px": 1.0,
                "separator_band_observation_id": "separator-band:1",
                "end_edge_observation_id": "boundary-edge:1",
                "next_start_edge_observation_id": "boundary-edge:2",
                "signed_gap_interval_px": {
                    "minimum": 10.0,
                    "maximum": 11.0,
                },
                "canonical_signed_gap_px": 10.0 - 5.0e-10,
            },
        ]

        self.assertEqual(_validate_adjacency_relations(relations), {})

    def _process_pixels(
        self,
        root: Path,
        pixels: np.ndarray,
        format_id: str = "135",
        requested_count: int | None = 3,
    ):
        root.mkdir(parents=True, exist_ok=True)
        source = (root / f"{format_id}.tif").resolve()
        tifffile.imwrite(
            source,
            _rgb16(pixels),
            photometric="rgb",
            planarconfig="contig",
        )
        output = root / "output"
        configuration = get_detection_configuration(format_id, requested_count)
        return process_one(
            PlannedSource(1, source, source.stem),
            _run_config(
                source,
                output,
                format_id,
                requested_count,
            ),
            configuration,
            output,
        )

    def test_zero_anchor_capacity_is_review_in_v5_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            outcome = self._process_pixels(
                Path(temporary),
                np.zeros((100, 720), dtype=np.uint16),
            )
        self.assertIsInstance(outcome, CompletedInput)
        assert isinstance(outcome, CompletedInput)
        record = outcome.result
        self.assertEqual(record["schema_id"], REPORT_SCHEMA_ID)
        self.assertEqual(record["schema_revision"], REPORT_SCHEMA_REVISION)
        self.assertEqual(record["decision"]["status"], "needs_review")
        self.assertEqual(record["photo_geometry"]["output_slot_count"], 3)
        self.assertEqual(
            record["photo_geometry"]["resolved_output_slots"],
            {"lane_output_slot_counts": [3]},
        )
        self.assertEqual(
            len(record["photo_geometry"]["slot_identities"]),
            3,
        )
        lane = record["photo_geometry"]["lanes"][0]
        self.assertEqual(lane["cross_status"], "unresolved")
        self.assertIsNone(lane["cross_retained_proposal_basis"])
        self.assertIsNone(lane["cross_line_projection_basis"])
        self.assertIsNone(lane["cross_height_projection_basis"])
        self.assertIsNone(lane["cross_height_inference_basis"])
        self.assertEqual(
            lane["cross_failure_kind"],
            "direct_evidence_unavailable",
        )
        self.assertEqual(
            lane["cross_failure_reason"],
            "cross fit requires top or bottom direct evidence",
        )
        self.assertEqual(outcome.artifacts.frame_outputs, ())
        self.assertEqual(
            tuple(
                item["code"]
                for item in record["candidate_gate"]["checks"]
            ),
            CANDIDATE_GATE_CHECK_CODES,
        )
        self.assertTrue(
            all(
                item["final_review_reason"] is None
                for item in record["candidate_gate"]["checks"]
            )
        )
        finalization = record["output"]["finalization"]
        self.assertFalse(finalization["frame_export_eligible"])
        self.assertFalse(finalization["frame_export_performed"])
        self.assertEqual(finalization["official_tiff_count"], 0)
        self.assertEqual(finalization["output_footprints"], [])
        self.assertEqual(
            record["output"]["tiff_fidelity"]["validation"],
            "not_created",
        )

    def test_default_count_without_photo_geometry_is_review(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            outcome = self._process_pixels(
                Path(temporary),
                np.zeros((100, 720), dtype=np.uint16),
                requested_count=None,
            )
        self.assertIsInstance(outcome, CompletedInput)
        assert isinstance(outcome, CompletedInput)
        self.assertEqual(outcome.result["decision"]["status"], "needs_review")
        self.assertEqual(outcome.artifacts.frame_outputs, ())

    def test_explicit_count_equal_to_holder_count_has_no_center_authority(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            outcome = self._process_pixels(
                Path(temporary),
                np.zeros((1000, 2972), dtype=np.uint16),
                format_id="120-67",
                requested_count=2,
            )
        self.assertIsInstance(outcome, CompletedInput)
        assert isinstance(outcome, CompletedInput)
        resolved = outcome.result["photo_geometry"]["resolved_slot_count"]
        self.assertEqual(resolved["output_count"], 2)
        self.assertEqual(resolved["holder_full_count"], 2)
        self.assertEqual(
            resolved["authority"],
            "user_explicit_count",
        )
        self.assertNotIn("holder_layout_authority", resolved)
        self.assertEqual(outcome.artifacts.frame_outputs, ())

    def test_current_report_rejects_false_tiff_readback_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            outcome = self._process_pixels(
                Path(temporary),
                np.zeros((100, 720), dtype=np.uint16),
            )
        self.assertIsInstance(outcome, CompletedInput)
        assert isinstance(outcome, CompletedInput)
        record = deepcopy(outcome.result)
        record["output"]["tiff_fidelity"]["validation"] = "pixel_validated"
        with self.assertRaises(ValueError):
            validate_current_report_record(record)

    def test_current_report_accepts_holder_slot_subset_search_authority(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            outcome = self._process_pixels(
                Path(temporary),
                np.zeros((100, 720), dtype=np.uint16),
            )
        self.assertIsInstance(outcome, CompletedInput)
        assert isinstance(outcome, CompletedInput)
        record = deepcopy(outcome.result)
        record["photo_geometry"]["lanes"][0]["coarse_strip_support"][
            "long_authority"
        ] = "holder_slot_subset_conservative"

        validate_current_report_record(record)

        record["photo_geometry"]["lanes"][0]["coarse_strip_support"][
            "short_authority"
        ] = "holder_slot_subset_conservative"
        with self.assertRaisesRegex(
            ValueError,
            "template alignment summary is invalid",
        ):
            validate_current_report_record(record)

    def test_current_report_binds_all_source_extent_representations(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            outcome = self._process_pixels(
                Path(temporary), np.zeros((100, 720), dtype=np.uint16)
            )
        self.assertIsInstance(outcome, CompletedInput)
        assert isinstance(outcome, CompletedInput)
        validate_current_report_record(outcome.result)
        paths = (
            ("input", "profile", "shape", 1),
            ("input", "profile", "orientation", "canonical_width"),
            ("measurement", "source_extent", "width"),
            ("runtime_identity", "source", "orientation", "canonical_extent", "width"),
            ("output", "finalization", "deskew_assessment", "transform", "source_extent", "width"),
        )
        for path in paths:
            invalid = deepcopy(outcome.result)
            target = invalid
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] += 1000
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "source extent"):
                validate_current_report_record(invalid)

    def test_direct_role_report_separates_coordinate_and_evidence_group(self) -> None:
        authority = {
            "state": "supported",
            "facts": [
                {
                    "role_index": 0,
                    "lane_ordinal": 1,
                    "role": "start",
                    "observation_id": "boundary-edge:1",
                    "evidence_group_id": "separator-component:1",
                    "independent_support_region_count": 3,
                    "bases": ["source_wide_edge"],
                    "blocking_material_conflict_ids": [],
                    "state": "supported",
                    "trace_coordinates_px": [0, 10, 20],
                    "supporting_outer_material_observation_ids": [],
                    "width_excluded_material_conflict_ids": [],
                    "conflict_exclusion_width_px": None,
                    "supporting_native_compartment_band_ids": [],
                    "supporting_native_compartment_face_ids": [],
                }
            ],
            "unsupported_role_indices": [],
            "reason": None,
        }
        _validate_direct_role_binding_authority(authority)

        partial = deepcopy(authority)
        partial["facts"][0]["bases"] = ["partial_height_separator_pair"]
        for regions in (2, 3):
            partial["facts"][0]["independent_support_region_count"] = regions
            _validate_direct_role_binding_authority(partial)
        partial["facts"][0]["independent_support_region_count"] = 1
        with self.assertRaisesRegex(ValueError, "direct-role authority fact"):
            _validate_direct_role_binding_authority(partial)

        del authority["facts"][0]["evidence_group_id"]
        with self.assertRaisesRegex(
            ValueError,
            "direct-role authority fact is invalid",
        ):
            _validate_direct_role_binding_authority(authority)

    def test_aperture_domain_report_retains_guaranteed_containment(self) -> None:
        authority = {
            "state": "supported",
            "facts": [
                {
                    "role_index": 1,
                    "observation_id": "boundary-edge:1",
                    "role_position_interval_px": {
                        "minimum": 100.0,
                        "maximum": 101.0,
                    },
                    "support_trace_interval_px": {
                        "minimum": 20.0,
                        "maximum": 80.0,
                    },
                    "guaranteed_aperture_interval_px": {
                        "minimum": 10.0,
                        "maximum": 90.0,
                    },
                    "basis": "enclosing_support_aperture",
                    "cross_observation_ids": ["cross:top", "cross:bottom"],
                    "state": "supported",
                    "failure_kind": None,
                }
            ],
            "unsupported_role_indices": [],
            "reason": None,
        }
        _validate_direct_role_aperture_domain_authority(authority)

        authority["facts"][0]["support_trace_interval_px"]["minimum"] = 5.0
        with self.assertRaisesRegex(
            ValueError,
            "direct-role aperture-domain fact is invalid",
        ):
            _validate_direct_role_aperture_domain_authority(authority)

        authority["facts"][0]["support_trace_interval_px"]["minimum"] = 20.0
        authority["facts"][0]["cross_observation_ids"] = []
        with self.assertRaisesRegex(
            ValueError,
            "direct-role aperture-domain fact is invalid",
        ):
            _validate_direct_role_aperture_domain_authority(authority)

    def test_direct_separator_projection_retains_local_native_binding(self) -> None:
        authority = {
            "state": "supported",
            "facts": [
                {
                    "role_index": 0,
                    "lane_ordinal": 1,
                    "role": "start",
                    "observation_id": "boundary-edge:1",
                    "evidence_group_id": "separator-component:1",
                    "independent_support_region_count": 3,
                    "bases": ["source_wide_edge"],
                    "blocking_material_conflict_ids": [],
                    "state": "supported",
                    "trace_coordinates_px": [0, 10, 20],
                    "supporting_outer_material_observation_ids": [],
                    "width_excluded_material_conflict_ids": [],
                    "conflict_exclusion_width_px": None,
                    "supporting_native_compartment_band_ids": [],
                    "supporting_native_compartment_face_ids": [],
                }
            ],
            "unsupported_role_indices": [],
            "reason": None,
        }
        projection = {
            "input_direct_role_authority": authority,
            "outcome": "direct_separator_refit",
            "basis": "direct_separator_gap",
            "projected_out_bindings": [],
            "retained_direct_constraint_rank": 0,
            "reason": None,
        }
        fit = {
            "role_bindings": [
                {
                    "use": "local_refinement",
                    "observation_id": "boundary-edge:1",
                }
            ]
        }

        _validate_phase_candidate_projection(projection, fit)

    def test_direct_lattice_conflict_projection_requires_unavailable_authority(
        self,
    ) -> None:
        authority = {
            "state": "unavailable",
            "facts": [
                {
                    "role_index": 0,
                    "lane_ordinal": 1,
                    "role": "start",
                    "observation_id": "boundary-edge:1",
                    "evidence_group_id": "boundary-edge:1",
                    "independent_support_region_count": 2,
                    "bases": [],
                    "blocking_material_conflict_ids": [],
                    "state": "unavailable",
                    "trace_coordinates_px": [0, 10],
                    "supporting_outer_material_observation_ids": [],
                    "width_excluded_material_conflict_ids": [],
                    "conflict_exclusion_width_px": None,
                    "supporting_native_compartment_band_ids": [],
                    "supporting_native_compartment_face_ids": [],
                }
            ],
            "unsupported_role_indices": [0],
            "reason": "direct role has no independent authority",
        }
        projection = {
            "input_direct_role_authority": authority,
            "outcome": "direct_lattice_conflict",
            "basis": None,
            "projected_out_bindings": [
                {"role_index": 0, "observation_id": "boundary-edge:1"}
            ],
            "retained_direct_constraint_rank": 3,
            "reason": "validation-only coordinate conflicts with direct lattice",
        }
        fit = {"role_bindings": [None]}

        _validate_phase_candidate_projection(projection, fit)

        for field, invalid in (
            ("basis", "direct_rank_three"),
            ("reason", None),
            ("projected_out_bindings", []),
        ):
            with self.subTest(field=field):
                rejected = deepcopy(projection)
                rejected[field] = invalid
                with self.assertRaisesRegex(ValueError, "projection contract"):
                    _validate_phase_candidate_projection(rejected, fit)

        authority["state"] = "supported"
        authority["unsupported_role_indices"] = []
        authority["reason"] = None
        authority["facts"][0]["state"] = "supported"
        authority["facts"][0]["bases"] = ["source_wide_edge"]
        authority["facts"][0]["independent_support_region_count"] = 3
        projection["projected_out_bindings"] = []
        with self.assertRaisesRegex(ValueError, "projection contract"):
            _validate_phase_candidate_projection(projection, fit)

    def test_scan_canvas_contradiction_is_review_not_runtime_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            outcome = self._process_pixels(
                Path(temporary),
                np.arange(10_000, dtype=np.uint16).reshape(100, 100),
            )
        self.assertIsInstance(outcome, CompletedInput)
        assert isinstance(outcome, CompletedInput)
        record = outcome.result
        self.assertEqual(record["decision"]["status"], "needs_review")
        self.assertIn(
            FINAL_REASON_NO_LEGAL_PLACEMENT,
            record["decision"]["final_review_reasons"],
        )

    def test_input_read_failure_remains_runtime_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with mock.patch(
                "x5crop.runtime.workflow.read_tiff",
                side_effect=OSError("synthetic read failure"),
            ):
                outcome = self._process_pixels(
                    root,
                    np.zeros((100, 720), dtype=np.uint16),
                )
        self.assertIsInstance(outcome, FailedInput)
        assert isinstance(outcome, FailedInput)
        self.assertEqual(outcome.failure_stage, FailureStage.IMAGE_READ)
        self.assertEqual(outcome.artifacts.frame_outputs, ())
        self.assertIn("synthetic read failure", outcome.error_message)

    def test_non_v5_tiff_domain_is_runtime_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = (root / "gray.tif").resolve()
            tifffile.imwrite(source, np.zeros((100, 720), dtype=np.uint8))
            output = root / "output"
            configuration = get_detection_configuration("135", 3)
            outcome = process_one(
                PlannedSource(1, source, "gray"),
                _run_config(source, output),
                configuration,
                output,
            )
        self.assertIsInstance(outcome, FailedInput)
        assert isinstance(outcome, FailedInput)
        self.assertEqual(outcome.failure_stage, FailureStage.INPUT_PROFILE)

    def test_debug_analysis_and_normal_run_each_detect_fresh(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = (root / "135.tif").resolve()
            tifffile.imwrite(
                source,
                _rgb16(np.zeros((100, 720), dtype=np.uint16)),
                photometric="rgb",
                planarconfig="contig",
            )
            configuration = get_detection_configuration("135", 3)
            planned = PlannedSource(1, source, source.stem)
            analysis_output = root / "analysis"
            analysis_outcome = process_one(
                planned,
                _run_config(
                    source,
                    analysis_output,
                    debug_analysis=True,
                ),
                configuration,
                analysis_output,
            )
            self.assertIsInstance(analysis_outcome, CompletedInput)
            assert isinstance(analysis_outcome, CompletedInput)
            self.assertFalse(
                analysis_outcome.result["output"]["finalization"][
                    "frame_export_requested"
                ]
            )
            self.assertIsNone(analysis_outcome.artifacts.review_copy)
            self.assertIsNotNone(analysis_outcome.artifacts.debug_analysis)
            normal_output = root / "normal"
            with mock.patch(
                "x5crop.runtime.workflow.prepare_detection_workspace",
                wraps=__import__(
                    "x5crop.runtime.workflow", fromlist=["prepare_detection_workspace"]
                ).prepare_detection_workspace,
            ) as detector:
                normal_outcome = process_one(
                    planned,
                    _run_config(source, normal_output),
                    configuration,
                    normal_output,
                )
            self.assertTrue(detector.called)
            self.assertIsInstance(normal_outcome, CompletedInput)
            assert isinstance(normal_outcome, CompletedInput)
            self.assertTrue(
                normal_outcome.result["output"]["finalization"][
                    "frame_export_requested"
                ]
            )
            self.assertIsNotNone(normal_outcome.artifacts.review_copy)
            self.assertIsNone(normal_outcome.artifacts.debug_analysis)

    @mock.patch(
        "x5crop.detection.photo_geometry.exterior_region_measurement.measure_exterior_region",
        side_effect=AssertionError("production must not request dense exterior pixels"),
    )
    def test_production_report_is_compact_and_debug_report_has_development_detail(self, dense_measure) -> None:
        from x5crop.detection.photo_geometry.exterior_region_measurement import ExteriorRegionQuery

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = (root / "135.tif").resolve()
            tifffile.imwrite(
                source,
                _rgb16(np.zeros((100, 720), dtype=np.uint16)),
                photometric="rgb",
                planarconfig="contig",
            )
            configuration = get_detection_configuration("135", 3)
            planned = PlannedSource(1, source, source.stem)
            analysis_output = root / "analysis"
            analysis_outcome = process_one(
                planned,
                _run_config(
                    source,
                    analysis_output,
                    debug_analysis=True,
                ),
                configuration,
                analysis_output,
            )
            self.assertIsInstance(analysis_outcome, CompletedInput)
            assert isinstance(analysis_outcome, CompletedInput)
            normal_output = root / "normal"
            outcome = process_one(
                planned,
                _run_config(source, normal_output),
                configuration,
                normal_output,
            )
            self.assertIsInstance(outcome, CompletedInput)
            assert isinstance(outcome, CompletedInput)
            self.assertEqual(analysis_outcome.result["detail_level"], "development")
            self.assertIsNotNone(analysis_outcome.result["development"])
            self.assertIn(
                "separator_support_components",
                analysis_outcome.result["development"]["lanes"][0][
                    "observations"
                ],
            )
            self.assertIn(
                "outer_material_boundaries",
                analysis_outcome.result["development"]["lanes"][0][
                    "observations"
                ],
            )
            validate_current_report_record(analysis_outcome.result)
            validate_current_report_record(outcome.result)
            dense_measure.assert_not_called()
            production_region = outcome.result["photo_geometry"]["lanes"][0]["exterior_region_measurement"]
            development_region = analysis_outcome.result["development"]["measurement"]["exterior_regions"][0]
            self.assertEqual(development_region, production_region)
            self.assertEqual(production_region["availability"], "not_requested")
            self.assertEqual(production_region["sides"], [])
            work = analysis_outcome.result["development"]["lanes"][0]["measurement_work"]
            self.assertIsNone(work["exterior_work"])
            self.assertEqual(work["measurement_query_count"], len(work["coverage_receipts"]))
            self.assertEqual(work["completed_query_count"], sum(row["complete"] for row in work["coverage_receipts"]))
            self.assertEqual(outcome.result["candidate_gate"], analysis_outcome.result["candidate_gate"])
            self.assertEqual(outcome.result["decision"], analysis_outcome.result["decision"])
            for field in ("output_footprints", "final_boxes"):
                self.assertEqual(outcome.result["output"]["finalization"][field],
                                 analysis_outcome.result["output"]["finalization"][field])
            for target in ("production", "development"):
                for fault in ("missing", "source_box", "source_scale", "plan", "lane", "layout", "availability", "work"):
                    invalid = deepcopy(outcome.result if target == "production" else analysis_outcome.result)
                    lane = invalid["photo_geometry"]["lanes"][0]
                    region = lane["exterior_region_measurement"]
                    if fault == "missing":
                        lane.pop("exterior_region_measurement")
                    elif fault == "source_box":
                        region["query"]["work_box"]["right"] -= 1
                    elif fault == "source_scale":
                        region["query"]["scale_px_per_mm"] *= 2
                    elif fault == "plan":
                        region["query"]["registration_provenance_id"] = "another-plan"
                    elif fault == "lane":
                        region["query"]["lane_id"] = "lane:another"
                    elif fault == "layout":
                        region["query"]["layout"] = "vertical"
                    elif fault == "availability":
                        region["availability"] = "query_unobservable"
                    else:
                        region["work"]["pixel_query_count"] = 1
                    if fault in {"source_box", "source_scale", "plan", "lane", "layout"}:
                        # Preserve internal identity so the ordinary source
                        # authority, rather than a stale digest, rejects it.
                        query = ExteriorRegionQuery(**(region["query"] | {
                            "work_box": Box(**region["query"]["work_box"]),
                        }))
                        region["work"]["query_id"] = query.query_id
                    with self.subTest(target=target, fault=fault), self.assertRaises(ValueError):
                        validate_current_report_record(invalid)
            for field in (
                "proposal_projection_count", "proposal_output_evaluation_count",
                "proposal_budget_evaluation_count", "placement_feature_evaluation_count",
            ):
                invalid = deepcopy(analysis_outcome.result)
                invalid["development"]["lanes"][0]["work"][field] += 100
                with self.subTest(field=field), self.assertRaises(ValueError):
                    validate_current_report_record(invalid)
            inconsistent_alternatives = deepcopy(analysis_outcome.result)
            inconsistent_alternatives["development"]["lanes"][0]["alternative_placement_proposals"] = [{}]
            with self.assertRaisesRegex(ValueError, "development template ledger"):
                validate_current_report_record(inconsistent_alternatives)
            obsolete = deepcopy(analysis_outcome.result)
            obsolete_phase = obsolete["development"]["lanes"][0][
                "phase_competition"
            ]
            obsolete_phase["best_phase_candidate_direct_role_authority"] = (
                obsolete_phase["best_phase_candidate_authority_projection"]
            )
            with self.assertRaisesRegex(
                ValueError,
                "PhaseFitResult fields changed",
            ):
                validate_current_report_record(obsolete)
            inconsistent = deepcopy(analysis_outcome.result)
            inconsistent_receipt = inconsistent["development"]["lanes"][0][
                "phase_competition"
            ]["receipt"]
            inconsistent_receipt[
                "candidate_direct_role_projection_evaluation_count"
            ] += 1
            with self.assertRaisesRegex(
                ValueError,
                "phase-candidate authority work is inconsistent",
            ):
                validate_current_report_record(inconsistent)
            invalid_width_topology = deepcopy(analysis_outcome.result)
            invalid_width_topology["photo_geometry"]["lanes"][0][
                "source_frame_width_topology_assessment"
            ] = {}
            with self.assertRaisesRegex(
                ValueError,
                "source-W topology assessment schema",
            ):
                validate_current_report_record(invalid_width_topology)
            self.assertEqual(outcome.result["detail_level"], "production")
            self.assertIsNone(outcome.result["development"])
            production_geometry = outcome.result["photo_geometry"]
            self.assertEqual(
                analysis_outcome.result["photo_geometry"]["lanes"][0]["alternative_placement_proposals"],
                production_geometry["lanes"][0]["alternative_placement_proposals"],
            )
            self.assertNotIn(
                "legal_combination_count",
                production_geometry["source_placement_selection"],
            )
            for lane in production_geometry["lanes"]:
                self.assertFalse(
                    {
                        "observation_counts",
                        "complete_chain_count",
                        "cluster_count",
                        "selected_cluster_id",
                    }
                    & set(lane)
                )

    def test_existing_output_is_refused_and_never_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = (root / "135.tif").resolve()
            tifffile.imwrite(
                source,
                _rgb16(np.zeros((100, 720), dtype=np.uint16)),
                photometric="rgb",
                planarconfig="contig",
            )
            production = root / "MyCrops"
            analysis_options = RuntimeOptions(
                input_path=source,
                output_dir=production,
                format_id="135",
                layout="horizontal",
                requested_count=3,
                debug_analysis=True,
                jobs=1,
            )
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run_options(analysis_options), 0)
            self.assertTrue((production / REPORT_JSONL_NAME).is_file())
            self.assertTrue(any((production / "_debug_analysis").glob("*.jpg")))
            self.assertFalse(any(production.glob("*.tif")))
            self.assertFalse((production / "needs_review").exists())

            normal_options = RuntimeOptions(
                input_path=source,
                output_dir=production,
                format_id="135",
                layout="horizontal",
                requested_count=3,
                debug_analysis=False,
                jobs=1,
            )
            original_report = (production / REPORT_JSONL_NAME).read_bytes()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run_options(normal_options), 3)
            self.assertEqual(
                (production / REPORT_JSONL_NAME).read_bytes(),
                original_report,
            )


if __name__ == "__main__":
    unittest.main()
