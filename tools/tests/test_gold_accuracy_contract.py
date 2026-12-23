from __future__ import annotations

import copy
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.manual_annotation.model import EVALUATION_ROLE_CONTRACT
from tools.regression import accuracy
from tools.regression.accuracy import (
    DEVELOPMENT_GOLD_COHORT_PATH,
    DEVELOPMENT_GOLD_COHORT_SCHEMA,
    DEVELOPMENT_GOLD_COMPLETION_SCOPE,
    validate_count_variant_references,
    validate_gold_evaluation_role,
    validate_gold_source_identities,
    validate_release_gold_task_result,
)
from tools.regression.gold_cohort import build_gold_cohort_records
from tools.tests.template_runtime_test_support import retained_proposal_fixture
from x5crop.report.read_models import typed_read_model
from tools.regression.gold_analysis import (
    RETAINED_PLACEMENT_SCOPE,
    _retained_placement_gold_labels,
    _retained_placement_summary,
    main as gold_analysis_main,
)
from tools.regression.diagnostic_cohort import DIAGNOSTIC_COHORT_PATH
from tools.regression.gold_geometry import (
    GOLD_ACCEPTANCE_CONTRACT,
    _has_frame_overlap,
    gold_frame_diagnostics,
    ordered_gold_mapping,
    placement_proposal_gold_diagnostics,
    validate_approved_geometry,
    validate_proposal_coverage,
    validate_selected_candidate_coverage,
)


def _frame(polygon: list[list[float]]) -> dict[str, object]:
    return {
        "frame_index": 1,
        "polygon_source_pixel_center_coordinates": polygon,
    }


def _output(
    polygon: list[list[float]],
    *,
    frame_width: float = 560.0,
    frame_height: float = 560.0,
    center: tuple[float, float] | None = None,
    strip_orientation: str = "horizontal",
    source_geometry_id: str = "test-source-geometry",
    margin_ratio_per_side: float = 0.03,
) -> dict[str, object]:
    x_min = min(point[0] for point in polygon)
    x_max = max(point[0] for point in polygon)
    y_min = min(point[1] for point in polygon)
    y_max = max(point[1] for point in polygon)
    requested_width = frame_width * (1.0 + 2.0 * margin_ratio_per_side)
    requested_height = frame_height * (1.0 + 2.0 * margin_ratio_per_side)
    center_x, center_y = (
        ((x_min + x_max) / 2.0, (y_min + y_max) / 2.0)
        if center is None else center
    )
    if strip_orientation == "vertical":
        requested_width, requested_height = requested_height, requested_width
    requested = [
        [center_x - requested_width / 2.0, center_y - requested_height / 2.0],
        [center_x + requested_width / 2.0, center_y - requested_height / 2.0],
        [center_x + requested_width / 2.0, center_y + requested_height / 2.0],
        [center_x - requested_width / 2.0, center_y + requested_height / 2.0],
    ]
    return {
        "requested_source_footprint": requested,
        "required_source_footprint": polygon,
        "fixed_size": {
            "source_geometry_id": source_geometry_id,
            "frame_width_px": frame_width,
            "frame_height_px": frame_height,
            "margin_ratio_per_side": margin_ratio_per_side,
        },
    }


def _add_fixed_size_metadata(output: dict[str, object]) -> None:
    requested = output["requested_source_footprint"]
    x_values = [float(point[0]) for point in requested]
    y_values = [float(point[1]) for point in requested]
    output["fixed_size"] = {
        "source_geometry_id": "test-retained-source-geometry",
        "frame_width_px": (max(x_values) - min(x_values)) / 1.06,
        "frame_height_px": (max(y_values) - min(y_values)) / 1.06,
        "margin_ratio_per_side": 0.03,
    }


def _basis_line(
    line_id: str,
    review_basis: str,
    points: list[list[float]],
) -> dict[str, object]:
    return {
        "line_id": line_id,
        "review_basis": review_basis,
        "points_raw": points,
    }


def _directional_geometry(
    polygon: list[list[float]],
    *,
    start_basis: str = "directly_visible",
) -> dict[str, object]:
    return {
        "format_id": "120-66",
        "count": 1,
        "strip_orientation": "horizontal",
        "coordinate_system": {
            "origin": "top_left",
            "x_direction": "right",
            "y_direction": "down",
            "continuous_coordinates": "raw_tiff_raster_pixel_centers",
            "canonical_extent": {"width": 560, "height": 560},
            "orientation_mapping": {
                "original_tag": 1,
                "raw_to_canonical": [
                    [1.0, 0.0, 0.0],
                    [0.0, 1.0, 0.0],
                    [0.0, 0.0, 1.0],
                ],
                "canonical_to_raw": [
                    [1.0, 0.0, 0.0],
                    [0.0, 1.0, 0.0],
                    [0.0, 0.0, 1.0],
                ],
            },
        },
        "shared_edges": [
            _basis_line("E1", "directly_visible", [[0.0, 0.0], [560.0, 0.0]]),
            _basis_line("E2", "directly_visible", [[0.0, 560.0], [560.0, 560.0]]),
        ],
        "boundary_pool": [
            _basis_line("B001", start_basis, [[0.0, 0.0], [0.0, 560.0]]),
            _basis_line("B002", "directly_visible", [[560.0, 0.0], [560.0, 560.0]]),
        ],
        "slots": [
            {
                "ordinal": 1,
                "slot_kind": "image",
                "reference_geometry": {
                    "kind": "boundary_pair",
                    "start_boundary_id": "B001",
                    "end_boundary_id": "B002",
                },
            }
        ],
        "adjacencies": [],
        "frames": [_frame(polygon)],
        "evaluation_role": {
            "contract": EVALUATION_ROLE_CONTRACT,
            "cohort_role": "nominal",
            "reasons": [],
        },
    }


def _orientation_eight_directional_geometry() -> dict[str, object]:
    """One non-square raw TIFF authority mapped to canonical horizontal space."""

    canonical_polygon = [
        [20.0, 10.0],
        [580.0, 10.0],
        [580.0, 90.0],
        [20.0, 90.0],
    ]

    def to_raw(point: list[float]) -> list[float]:
        return [99.0 - point[1], point[0]]

    return {
        "format_id": "120-66",
        "count": 1,
        "strip_orientation": "horizontal",
        "coordinate_system": {
            "origin": "top_left",
            "x_direction": "right",
            "y_direction": "down",
            "continuous_coordinates": "raw_tiff_raster_pixel_centers",
            "canonical_extent": {"width": 600, "height": 100},
            "orientation_mapping": {
                "original_tag": 8,
                "raw_to_canonical": [
                    [0.0, 1.0, 0.0],
                    [-1.0, 0.0, 99.0],
                    [0.0, 0.0, 1.0],
                ],
                "canonical_to_raw": [
                    [0.0, -1.0, 99.0],
                    [1.0, 0.0, 0.0],
                    [0.0, 0.0, 1.0],
                ],
            },
        },
        "shared_edges": [
            _basis_line(
                "E1",
                "directly_visible",
                [to_raw([0.0, 10.0]), to_raw([600.0, 10.0])],
            ),
            _basis_line(
                "E2",
                "directly_visible",
                [to_raw([0.0, 90.0]), to_raw([600.0, 90.0])],
            ),
        ],
        "boundary_pool": [
            _basis_line(
                "B001",
                "directly_visible",
                [to_raw([20.0, 10.0]), to_raw([20.0, 90.0])],
            ),
            _basis_line(
                "B002",
                "directly_visible",
                [to_raw([580.0, 10.0]), to_raw([580.0, 90.0])],
            ),
        ],
        "slots": [
            {
                "ordinal": 1,
                "slot_kind": "image",
                "reference_geometry": {
                    "kind": "boundary_pair",
                    "start_boundary_id": "B001",
                    "end_boundary_id": "B002",
                },
            }
        ],
        "adjacencies": [],
        "frames": [_frame([to_raw(point) for point in canonical_polygon])],
        "evaluation_role": {
            "contract": EVALUATION_ROLE_CONTRACT,
            "cohort_role": "nominal",
            "reasons": [],
        },
    }


def _basis_aware_record(
    *,
    start_basis: str = "human_width_estimate",
) -> dict[str, object]:
    gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
    return {
        "sample_id": "estimated-start",
        "format_id": "120-66",
        "cohort_role": "nominal",
        "confirmed_geometry": _directional_geometry(
            gold,
            start_basis=start_basis,
        ),
    }


def _approved_report(polygon: list[list[float]]) -> dict[str, object]:
    output = _output(polygon)
    return {
        "decision": {"status": "approved_auto"},
        "photo_geometry": {"lanes": [{"output_footprints": [output]}]},
        "output": {"finalization": {"output_footprints": [output]}},
    }


def _source_clipped_record(
    *,
    start_basis: str = "human_width_estimate",
) -> dict[str, object]:
    record = _basis_aware_record(start_basis=start_basis)
    geometry = record["confirmed_geometry"]
    geometry["shared_edges"][0]["points_raw"] = [
        [0.0, -20.0], [560.0, 20.0],
    ]
    geometry["slots"][0]["slot_kind"] = "source_truncated"
    geometry["frames"][0]["polygon_source_pixel_center_coordinates"] = [
        [0.0, 0.0], [280.0, 0.0], [560.0, 20.0],
        [560.0, 560.0], [0.0, 560.0],
    ]
    return record


class GoldAccuracyContractTest(unittest.TestCase):
    def test_floating_partial_role_is_recomputed_from_frozen_geometry(self) -> None:
        gold = [
            [560.0, 0.0],
            [1120.0, 0.0],
            [1120.0, 560.0],
            [560.0, 560.0],
        ]
        geometry = _directional_geometry(
            gold,
            start_basis="visible_content_limit",
        )
        geometry["coordinate_system"]["canonical_extent"] = {
            "width": 1681,
            "height": 560,
        }
        geometry["shared_edges"] = [
            _basis_line(
                "E1",
                "directly_visible",
                [[0.0, 0.0], [1680.0, 0.0]],
            ),
            _basis_line(
                "E2",
                "directly_visible",
                [[0.0, 560.0], [1680.0, 560.0]],
            ),
        ]
        geometry["boundary_pool"] = [
            _basis_line(
                "B001",
                "visible_content_limit",
                [[560.0, 0.0], [560.0, 560.0]],
            ),
            _basis_line(
                "B002",
                "directly_visible",
                [[1120.0, 0.0], [1120.0, 560.0]],
            ),
        ]
        geometry["evaluation_role"] = {
            "contract": EVALUATION_ROLE_CONTRACT,
            "cohort_role": "challenge",
            "reasons": ["two_sided_floating_partial_sequence"],
        }
        record = {
            "sample_id": "floating-partial",
            "format_id": "120-66",
            "cohort_role": "challenge",
            "confirmed_geometry": geometry,
        }

        validate_gold_evaluation_role(record)

        record["cohort_role"] = "nominal"
        with self.assertRaisesRegex(ValueError, "evaluation role is invalid"):
            validate_gold_evaluation_role(record)

    def test_cohort_role_must_match_frozen_human_evidence(self) -> None:
        record = _basis_aware_record()
        validate_gold_evaluation_role(record)

        record["cohort_role"] = "challenge"
        with self.assertRaisesRegex(ValueError, "evaluation role is invalid"):
            validate_gold_evaluation_role(record)

        record = _basis_aware_record()
        record["confirmed_geometry"]["evaluation_role"]["reasons"] = [
            "manually_overridden"
        ]
        with self.assertRaisesRegex(ValueError, "evaluation role is invalid"):
            validate_gold_evaluation_role(record)

    def test_tracked_cohort_contains_every_current_confirmed_task(self) -> None:
        records = [
            json.loads(line)
            for line in DEVELOPMENT_GOLD_COHORT_PATH.read_text(
                encoding="utf-8"
            ).splitlines()
            if line.strip()
        ]
        diagnostic_count = sum(
            bool(line.strip())
            for line in DIAGNOSTIC_COHORT_PATH.read_text(
                encoding="utf-8"
            ).splitlines()
        )
        self.assertEqual(len(records), diagnostic_count)
        self.assertEqual(len({row["sample_id"] for row in records}), len(records))
        self.assertTrue(
            all(
                row["cohort_schema"] == DEVELOPMENT_GOLD_COHORT_SCHEMA
                for row in records
            )
        )
        self.assertTrue(
            all(
                row["completion_scope"] == DEVELOPMENT_GOLD_COMPLETION_SCOPE
                for row in records
            )
        )
        self.assertTrue(
            all(
                row["confirmed_geometry"]["status"] == "user_confirmed"
                for row in records
            )
        )

    def test_empty_cohort_still_fails_as_incomplete(self) -> None:
        with TemporaryDirectory() as temporary:
            empty = Path(temporary) / "gold.jsonl"
            empty.write_text("", encoding="utf-8")
            with patch.object(accuracy, "DEVELOPMENT_GOLD_COHORT_PATH", empty):
                with self.assertRaisesRegex(ValueError, "calibration is incomplete"):
                    validate_gold_source_identities()
                error = io.StringIO()
                with redirect_stderr(error):
                    self.assertEqual(gold_analysis_main(("--gate", "release")), 1)
        self.assertIn("calibration is incomplete", error.getvalue())

    def test_cohort_record_is_a_deterministic_binding_of_confirmed_geometry(
        self,
    ) -> None:
        tracked = json.loads(
            next(
                line
                for line in DEVELOPMENT_GOLD_COHORT_PATH.read_text(
                    encoding="utf-8"
                ).splitlines()
                if line.strip()
            )
        )
        diagnostic = {
            "sample_id": tracked["sample_id"],
            "sort_index": 1,
            "source_relative_path": tracked["source_relative_path"],
            "source_sha256": tracked["source_sha256"],
            "format_id": tracked["format_id"],
            "count": tracked["count"],
        }

        expected = copy.deepcopy(tracked)
        expected["acceptance_contract"] = GOLD_ACCEPTANCE_CONTRACT
        self.assertEqual(
            build_gold_cohort_records(
                [tracked["confirmed_geometry"]],
                [diagnostic],
            ),
            (expected,),
        )

    def test_incomplete_directional_geometry_is_rejected(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        record = {
            "sample_id": "incomplete",
            "confirmed_geometry": {
                "strip_orientation": "horizontal",
                "frames": [_frame(gold)],
            },
        }
        report = {
            "photo_geometry": {"lanes": [{"output_footprints": [_output(gold)]}]},
            "output": {"finalization": {"output_footprints": []}},
        }

        with self.assertRaisesRegex(
            ValueError,
            "gold directional evidence is incomplete",
        ):
            validate_selected_candidate_coverage(record, report)

    def test_frame_diagnostic_names_the_exact_inward_side(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        record = _basis_aware_record(start_basis="directly_visible")
        report = _approved_report(
            [[10.0, 0.0], [560.0, 0.0], [560.0, 560.0], [10.0, 560.0]]
        )

        diagnostics = gold_frame_diagnostics(record, report)

        self.assertEqual(len(diagnostics), 1)
        self.assertEqual(
            diagnostics[0]["inward_failure_sides"],
            ["sequence_start"],
        )
        self.assertNotIn("outward_budget_failure_sides", diagnostics[0])
        self.assertNotIn("outward_limit_px_by_side", diagnostics[0])
        witness, = diagnostics[0]["inward_failure_witnesses"]
        self.assertEqual(witness["side"], "sequence_start")
        self.assertEqual(witness["cause"], "gold_vertex_outside_output_half_plane")
        self.assertEqual(witness["output_edge_index"], 3)
        self.assertEqual(witness["output_edge"], [[10.0, 560.0], [10.0, 0.0]])
        self.assertEqual(witness["violating_gold_vertex_indices"], [0, 3])
        self.assertEqual(witness["minimum_signed_distance_px"], -10.0)

    def test_fixed_size_translation_that_contains_content_passes(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        translated = [
            [0.0, -28.0],
            [616.0, -28.0],
            [616.0, 588.0],
            [0.0, 588.0],
        ]
        record = _basis_aware_record(start_basis="directly_visible")

        validate_approved_geometry(record, _approved_report(translated))
        diagnostics, = gold_frame_diagnostics(record, _approved_report(translated))
        self.assertGreater(diagnostics["expansion_px_by_side"]["sequence_end"], 0.0)

    def test_fixed_size_dimension_tampering_fails_requested_rectangle_check(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        output = _output(gold)
        output["fixed_size"]["frame_width_px"] = 561.0
        record = _basis_aware_record(start_basis="directly_visible")

        with self.assertRaisesRegex(ValueError, "requested_source_footprint"):
            validate_approved_geometry(
                record,
                {"output": {"finalization": {"output_footprints": [output]}}},
            )

    def test_joint_size_cannot_hide_one_excessive_edge_or_shrink_the_area(self) -> None:
        polygon = [[0., 0.], [560., 0.], [560., 560.], [0., 560.]]
        record = _basis_aware_record(start_basis="directly_visible")
        output = _output(polygon)
        for width, height in ((617., 580.), (585., 595.), (594., 598.)):
            with self.subTest(width=width, height=height), self.assertRaisesRegex(ValueError, "fixed_size"):
                output["joint_spans_px"] = [width, height]
                validate_approved_geometry(record, {"output": {"finalization": {"output_footprints": [output]}}})

    def test_fixed_size_true_content_cut_still_fails_inward_check(self) -> None:
        cut = [[10.0, 0.0], [570.0, 0.0], [570.0, 560.0], [10.0, 560.0]]
        record = _basis_aware_record(start_basis="directly_visible")

        with self.assertRaisesRegex(
            ValueError,
            "approved output crosses user-confirmed inward baseline",
        ):
            validate_approved_geometry(
                record,
                {"output": {"finalization": {"output_footprints": [_output(cut)]}}},
            )

    def test_missing_fixed_size_metadata_fails_gold_comparison(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        output = _output(gold)
        del output["fixed_size"]
        record = _basis_aware_record(start_basis="directly_visible")

        with self.assertRaisesRegex(ValueError, "fixed_size metadata is invalid"):
            validate_approved_geometry(
                record,
                {"output": {"finalization": {"output_footprints": [output]}}},
            )

    def test_all_slots_share_fixed_size_identity_and_dimensions(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        geometry = _directional_geometry(gold)
        geometry["slots"].append(
            {
                "ordinal": 2,
                "slot_kind": "blank_exposure",
                "reference_geometry": {"kind": "not_applicable"},
            }
        )
        second = _output(gold)
        second["fixed_size"]["source_geometry_id"] = "other-source-geometry"
        record = {
            "sample_id": "fixed-size-slots",
            "format_id": "120-66",
            "confirmed_geometry": geometry,
        }
        report = {
            "output": {
                "finalization": {
                    "output_footprints": [_output(gold), second],
                }
            }
        }

        with self.assertRaisesRegex(ValueError, "differs between output slots"):
            validate_approved_geometry(record, report)

    def test_vertical_gold_maps_frame_width_to_canonical_sequence_axis(self) -> None:
        gold = [[100.0, 100.0], [200.0, 100.0], [200.0, 340.0], [100.0, 340.0]]
        geometry = _directional_geometry(gold)
        geometry["strip_orientation"] = "vertical"
        record = {
            "sample_id": "vertical-fixed-size",
            "format_id": "120-66",
            "confirmed_geometry": geometry,
        }
        output = _output(
            gold,
            frame_width=240.0,
            frame_height=100.0,
            strip_orientation="vertical",
        )

        validate_approved_geometry(
            record,
            {"output": {"finalization": {"output_footprints": [output]}}},
        )

    def test_corner_witness_does_not_mistake_side_name_for_contact_error(self) -> None:
        record = _basis_aware_record(start_basis="directly_visible")
        # W is displaced by 80 px while the long H edges safely enclose gold.
        # Very short corner edges still protect real half-planes and cannot
        # be discarded merely to improve the H-only diagnostic count.
        output = [
            [80.0, -19.994], [80.007, -20.0], [579.993, -20.0], [580.0, -19.994],
            [580.0, 579.994], [579.993, 580.0], [80.007, 580.0], [80.0, 579.994],
        ]
        for polygon in (output, list(reversed(output)), output[3:] + output[:3]):
            with self.subTest(polygon=polygon):
                report = _approved_report(polygon)
                with self.assertRaisesRegex(ValueError, "crosses user-confirmed inward baseline"):
                    validate_approved_geometry(record, report)
                diagnostic, = gold_frame_diagnostics(record, report)
                self.assertEqual(diagnostic["inward_failure_sides"],
                                 ["cross_high", "cross_low", "sequence_start"])
                cross = [w for w in diagnostic["inward_failure_witnesses"] if w["side"].startswith("cross_")]
                self.assertEqual(len(cross), 2)
                self.assertTrue(all(0 < w["output_edge_length_px"] < .01 for w in cross))
                for witness in cross:
                    index = witness["output_edge_index"]
                    self.assertEqual(witness["output_edge"], [polygon[index], polygon[(index+1)%len(polygon)]])
                    self.assertLess(witness["minimum_signed_distance_px"], 0)
        rectangle = [[80.0, -20.0], [580.0, -20.0], [580.0, 580.0], [80.0, 580.0]]
        diagnostic, = gold_frame_diagnostics(record, _approved_report(rectangle))
        self.assertEqual(diagnostic["inward_failure_sides"], ["sequence_start"])

    def test_estimated_start_does_not_block_inward_accuracy(self) -> None:
        output = [[10.0, 0.0], [560.0, 0.0], [560.0, 560.0], [10.0, 560.0]]

        self.assertEqual(
            validate_release_gold_task_result(_basis_aware_record(), _approved_report(output)),
            "approved_auto",
        )

    def test_estimated_side_cannot_hide_an_entirely_missed_slot(self) -> None:
        record = _basis_aware_record()
        for first in (560.0, 640.0):
            with self.subTest(first=first):
                output = _output([[first, 0], [first + 560, 0], [first + 560, 560], [first, 560]])
                proposal = {"placement_id": "runner", "state": "generated", "output_footprints": [output]}
                report = {
                    "photo_geometry": {
                        "source_placement_proposal": {"state": "generated", "placement_ids": ["runner"]},
                        "lanes": [{"placement_proposal": proposal, "alternative_placement_proposals": [],
                                   "output_footprints": [output]}],
                    },
                    "output": {"finalization": {"output_footprints": [output]}},
                }
                for compare in (validate_proposal_coverage, validate_selected_candidate_coverage,
                                validate_approved_geometry):
                    with self.assertRaisesRegex(ValueError, "slot 1 has no area in common"):
                        compare(record, report)
                label = placement_proposal_gold_diagnostics(record, proposal)
                self.assertEqual(label["geometry_conformance"], "unsafe")
                frame, = label["frame_diagnostics"]
                self.assertFalse(frame["has_frame_overlap"])
                self.assertEqual(frame["inward_failure_sides"], [])
                self.assertEqual(frame["inward_failure_witnesses"], [])

    def test_frame_correspondence_uses_both_polygons_without_a_minimum_fraction(self) -> None:
        box = [[0, 0], [10, 0], [10, 10], [0, 10]]
        for first, expected in ((13, ()), (12, ()), (11.9999, (0,))):
            # Its bounding box overlaps, but the oblique edge may separate the interiors.
            clipped = [[8, first], [first, 8], [15, 8], [15, 15], [8, 15]]
            with self.subTest(first=first):
                self.assertEqual(_has_frame_overlap(clipped, box), bool(expected))
                self.assertEqual(_has_frame_overlap(box, clipped[::-1]), bool(expected))
                self.assertEqual(
                    ordered_gold_mapping([_frame(box)], [_output(clipped)], "horizontal", [frozenset()]),
                    expected,
                )

    def test_directly_visible_gold_requires_safe_crop_not_detector_line_match(
        self,
    ) -> None:
        output = [
            [-20.0, -20.0],
            [580.0, -20.0],
            [580.0, 580.0],
            [-20.0, 580.0],
        ]
        report = _approved_report(output)
        self.assertNotIn("observations", report["photo_geometry"])

        self.assertEqual(
            validate_release_gold_task_result(
                _basis_aware_record(start_basis="directly_visible"),
                report,
            ),
            "approved_auto",
        )

    def test_directional_check_does_not_depend_on_output_vertex_origin(self) -> None:
        output = [[560.0, 0.0], [560.0, 560.0], [10.0, 560.0], [10.0, 0.0]]

        self.assertEqual(
            validate_release_gold_task_result(_basis_aware_record(), _approved_report(output)),
            "approved_auto",
        )

    def test_outward_expansion_does_not_block_contained_content(self) -> None:
        output = [
            [-100.0, 0.0],
            [560.0, 0.0],
            [560.0, 560.0],
            [-100.0, 560.0],
        ]

        self.assertEqual(
            validate_release_gold_task_result(_basis_aware_record(), _approved_report(output)),
            "approved_auto",
        )

    def test_visible_content_limit_blocks_inward_accuracy(self) -> None:
        output = [[10.0, 0.0], [560.0, 0.0], [560.0, 560.0], [10.0, 560.0]]

        with self.assertRaisesRegex(
            ValueError,
            "approved output crosses user-confirmed inward baseline",
        ):
            validate_release_gold_task_result(
                _basis_aware_record(start_basis="visible_content_limit"),
                _approved_report(output),
            )

    def test_visible_content_limit_does_not_block_outward_budget(self) -> None:
        output = [
            [-100.0, 0.0],
            [560.0, 0.0],
            [560.0, 560.0],
            [-100.0, 560.0],
        ]

        self.assertEqual(
            validate_release_gold_task_result(
                _basis_aware_record(start_basis="visible_content_limit"),
                _approved_report(output),
            ),
            "approved_auto",
        )

    def test_visible_end_remains_blocking_when_start_is_estimated(self) -> None:
        output = [[0.0, 0.0], [559.0, 0.0], [559.0, 560.0], [0.0, 560.0]]

        with self.assertRaisesRegex(
            ValueError,
            "approved output crosses user-confirmed inward baseline",
        ):
            validate_release_gold_task_result(_basis_aware_record(), _approved_report(output))

    def test_outward_expansion_is_non_blocking_when_start_is_estimated(
        self,
    ) -> None:
        output = [[0.0, 0.0], [660.0, 0.0], [660.0, 560.0], [0.0, 560.0]]

        self.assertEqual(
            validate_release_gold_task_result(
                _basis_aware_record(), _approved_report(output)
            ),
            "approved_auto",
        )

    def test_source_truncated_outward_expansion_is_non_blocking(self) -> None:
        clipped_gold = [
            [0.0, 0.0],
            [200.0, 0.0],
            [560.0, 10.0],
            [560.0, 560.0],
            [0.0, 560.0],
        ]
        record = {
            "sample_id": "source-truncated",
            "format_id": "120-66",
            "cohort_role": "nominal",
            "confirmed_geometry": _directional_geometry(clipped_gold),
        }
        record["confirmed_geometry"]["slots"][0]["slot_kind"] = "source_truncated"
        output = [
            [-45.0, 0.0],
            [560.0, 0.0],
            [560.0, 560.0],
            [-45.0, 560.0],
        ]

        self.assertEqual(
            validate_release_gold_task_result(record, _approved_report(output)),
            "approved_auto",
        )

    def test_source_clipped_gold_contains_itself_for_partial_permissions(self) -> None:
        record = _source_clipped_record()
        polygon = record["confirmed_geometry"]["frames"][0][
            "polygon_source_pixel_center_coordinates"
        ]
        for output in (polygon, polygon[2:] + polygon[:2], list(reversed(polygon))):
            with self.subTest(output=output):
                report = _approved_report(output)
                validate_approved_geometry(record, report)
                self.assertEqual(
                    gold_frame_diagnostics(record, report)[0]["inward_failure_sides"],
                    [],
                )
                self.assertEqual(gold_frame_diagnostics(record, report)[0]["inward_failure_witnesses"], [])

    def test_source_clipped_diagnostics_agree_with_full_containment(self) -> None:
        record = _source_clipped_record(start_basis="directly_visible")
        polygon = record["confirmed_geometry"]["frames"][0][
            "polygon_source_pixel_center_coordinates"
        ]
        report = _approved_report(polygon)
        validate_approved_geometry(record, report)
        self.assertEqual(
            gold_frame_diagnostics(record, report)[0]["inward_failure_sides"],
            [],
        )

    def test_source_clipped_partial_crop_keeps_estimated_side_nonblocking(self) -> None:
        record = _source_clipped_record()
        output = [
            [10.0, 0.0], [280.0, 0.0], [560.0, 20.0],
            [560.0, 560.0], [10.0, 560.0],
        ]
        validate_approved_geometry(record, _approved_report(output))
        record["confirmed_geometry"]["boundary_pool"][0][
            "review_basis"
        ] = "visible_content_limit"
        with self.assertRaisesRegex(ValueError, "crosses user-confirmed inward baseline"):
            validate_approved_geometry(record, _approved_report(output))

    def test_source_clipped_subpixel_inset_remains_blocking(self) -> None:
        record = _source_clipped_record()
        for inset in (0.01, 0.5):
            output = [
                [10.0, inset], [280.0, inset], [560.0, 20.0 + inset],
                [560.0, 560.0], [10.0, 560.0],
            ]
            with self.subTest(inset=inset):
                report = _approved_report(output)
                with self.assertRaisesRegex(
                    ValueError, "crosses user-confirmed inward baseline",
                ):
                    validate_approved_geometry(record, report)
                self.assertEqual(
                    gold_frame_diagnostics(record, report)[0]["inward_failure_sides"],
                    ["cross_low"],
                )

    def test_source_cell_edge_is_not_silently_changed_to_pixel_center(self) -> None:
        record = _source_clipped_record()
        polygon = record["confirmed_geometry"]["frames"][0][
            "polygon_source_pixel_center_coordinates"
        ]
        polygon[0] = [0.0, -0.5]
        polygon[1] = [273.0, -0.5]
        output = [
            [0.0, 0.0], [280.0, 0.0], [560.0, 20.0],
            [560.0, 560.0], [0.0, 560.0],
        ]
        frozen = copy.deepcopy(record)
        with self.assertRaisesRegex(ValueError, "crosses user-confirmed inward baseline"):
            validate_approved_geometry(record, _approved_report(output))
        self.assertEqual(record, frozen)

    def test_partial_permissions_do_not_skip_unrepresented_protected_sides(self) -> None:
        for record, output in (
            (
                _source_clipped_record(),
                [[400.0, 280.0], [561.0, 21.0], [562.0, 200.0],
                 [562.0, 400.0], [561.0, 559.0]],
            ),
            (
                _basis_aware_record(),
                [[400.0, 280.0], [560.0, 1.0], [560.0, 559.0]],
            ),
        ):
            with self.subTest(output=output):
                report = _approved_report(output)
                with self.assertRaisesRegex(
                    ValueError, "crosses user-confirmed inward baseline",
                ):
                    validate_approved_geometry(record, report)
                self.assertEqual(
                    gold_frame_diagnostics(record, report)[0]["inward_failure_sides"],
                    ["cross_high", "cross_low"],
                )
                witnesses = gold_frame_diagnostics(record, report)[0]["inward_failure_witnesses"]
                self.assertEqual({item["side"] for item in witnesses}, {"cross_high", "cross_low"})
                self.assertTrue(any(item["cause"] == "protected_side_unrepresented" for item in witnesses))

    def test_challenge_review_keeps_candidate_accuracy_diagnostic_only(
        self,
    ) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        record = {
            "sample_id": "challenge-cut",
            "format_id": "120-66",
            "cohort_role": "challenge",
            "confirmed_geometry": _directional_geometry(gold),
        }
        report = {
            "decision": {"status": "needs_review"},
            "photo_geometry": {
                "lanes": [
                    {
                        "output_footprints": [
                            _output(
                                [
                                    [0.0, 0.0],
                                    [560.0, 0.0],
                                    [560.0, 559.0],
                                    [0.0, 559.0],
                                ]
                            )
                        ]
                    }
                ]
            },
            "output": {"finalization": {"output_footprints": []}},
        }

        self.assertEqual(
            validate_release_gold_task_result(record, report),
            "needs_review",
        )
        with self.assertRaisesRegex(
            ValueError,
            "candidate crosses user-confirmed inward baseline",
        ):
            validate_selected_candidate_coverage(record, report)

    def test_safe_challenge_automatic_approval_is_a_valid_result(self) -> None:
        record = _basis_aware_record(start_basis="directly_visible")
        record["cohort_role"] = "challenge"
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]

        self.assertEqual(
            validate_release_gold_task_result(record, _approved_report(gold)),
            "approved_auto",
        )

    def test_count_variants_share_one_physical_reference(self) -> None:
        records = [
            json.loads(line)
            for line in DEVELOPMENT_GOLD_COHORT_PATH.read_text(
                encoding="utf-8"
            ).splitlines()
            if line.strip()
        ]
        validate_count_variant_references(records)
        variants: dict[str, list[dict[str, object]]] = {}
        for record in records:
            variants.setdefault(record["source_sha256"], []).append(record)
        self.assertEqual(sum(len(rows) > 1 for rows in variants.values()), 4)

        pair = next(rows for rows in variants.values() if len(rows) > 1)
        changed = copy.deepcopy(pair)
        changed[1]["confirmed_geometry"]["frames"][0][
            "polygon_source_pixel_center_coordinates"
        ][0][0] += 1.0
        with self.assertRaisesRegex(ValueError, "shared Frame reference differs"):
            validate_count_variant_references(changed)

    def test_review_candidate_geometry_is_checked_without_official_outputs(
        self,
    ) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        record = {
            "sample_id": "candidate-review",
            "format_id": "120-66",
            "confirmed_geometry": _directional_geometry(gold),
        }
        report = {
            "photo_geometry": {"lanes": [{"output_footprints": [_output(gold)]}]},
            "output": {"finalization": {"output_footprints": []}},
        }

        self.assertTrue(validate_selected_candidate_coverage(record, report))

    def test_review_candidate_that_crosses_inward_baseline_is_rejected(
        self,
    ) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        record = {
            "sample_id": "candidate-cut",
            "format_id": "120-66",
            "confirmed_geometry": _directional_geometry(gold),
        }
        report = {
            "photo_geometry": {
                "source_placement_proposal": {"state": "generated"},
                "lanes": [
                    {
                        "output_footprints": [
                            _output(
                                [
                                    [0.0, 0.0],
                                    [560.0, 0.0],
                                    [560.0, 559.0],
                                    [0.0, 559.0],
                                ]
                            )
                        ]
                    }
                ]
            },
            "output": {"finalization": {"output_footprints": []}},
        }

        with self.assertRaisesRegex(
            ValueError,
            "candidate crosses user-confirmed inward baseline",
        ):
            validate_selected_candidate_coverage(record, report)

    def test_review_candidate_that_exceeds_old_outward_budget_is_retained(
        self,
    ) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        record = _basis_aware_record(start_basis="directly_visible")
        report = {
            "photo_geometry": {
                "source_placement_proposal": {"state": "generated"},
                "lanes": [
                    {
                        "output_footprints": [
                            _output(
                                [
                                    [-100.0, 0.0],
                                    [560.0, 0.0],
                                    [560.0, 560.0],
                                    [-100.0, 560.0],
                                ]
                            )
                        ]
                    }
                ]
            },
            "output": {"finalization": {"output_footprints": []}},
        }

        self.assertTrue(validate_selected_candidate_coverage(record, report))

    def test_review_without_selected_candidate_has_no_geometry_verdict(self) -> None:
        record = {
            "sample_id": "candidate-absent",
            "format_id": "120-66",
            "confirmed_geometry": _directional_geometry(
                [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]
            ),
        }
        report = {
            "photo_geometry": {"lanes": [{"output_footprints": []}]},
            "output": {"finalization": {"output_footprints": []}},
        }

        self.assertFalse(validate_selected_candidate_coverage(record, report))

    def test_review_proposal_is_checked_before_candidate_eligibility(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        record = {
            "sample_id": "proposal-review",
            "format_id": "120-66",
            "confirmed_geometry": _directional_geometry(gold),
        }
        report = {
            "photo_geometry": {
                "source_placement_proposal": {"state": "generated", "placement_ids": ["primary"]},
                "lanes": [
                    {
                        "placement_proposal": {
                            "placement_id": "primary", "state": "generated",
                            "output_footprints": [_output(gold)]
                        },
                        "alternative_placement_proposals": [],
                        "output_footprints": [],
                    }
                ]
            }
        }

        self.assertTrue(validate_proposal_coverage(record, report))
        self.assertFalse(validate_selected_candidate_coverage(record, report))

    def test_source_proposal_compares_the_referenced_complete_runner(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        record = {"sample_id": "runner-proposal", "format_id": "120-66",
                  "confirmed_geometry": _directional_geometry(gold)}
        runner = {"placement_id": "runner", "state": "generated", "output_footprints": [_output(gold)]}
        report = {"photo_geometry": {
            "source_placement_proposal": {"state": "generated", "placement_ids": ["runner"]},
            "lanes": [{"placement_proposal": {"placement_id": None, "state": "unavailable", "output_footprints": []},
                       "alternative_placement_proposals": [runner], "output_footprints": []}],
        }}
        self.assertTrue(validate_proposal_coverage(record, report))
        self.assertFalse(validate_selected_candidate_coverage(record, report))
        runner["output_footprints"] = [_output([[0.0, 0.0], [560.0, 0.0], [560.0, 559.0], [0.0, 559.0]])]
        with self.assertRaisesRegex(ValueError, "proposal crosses user-confirmed inward baseline"):
            validate_proposal_coverage(record, report)
        report["photo_geometry"]["source_placement_proposal"]["placement_ids"] = ["unknown"]
        with self.assertRaisesRegex(ValueError, "unavailable lane placement"):
            validate_proposal_coverage(record, report)

    def test_retained_placements_allow_multiple_gold_positives_and_unknown(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        record = {
            "sample_id": "retained-set", "format_id": "120-66", "count": 1,
            "confirmed_geometry": _directional_geometry(gold),
        }
        primary = typed_read_model(retained_proposal_fixture("best"))
        _add_fixed_size_metadata(primary["output_footprints"][0])
        primary["output_footprints"][0]["required_source_footprint"] = gold
        runner = typed_read_model(retained_proposal_fixture("runner"))
        _add_fixed_size_metadata(runner["output_footprints"][0])
        runner["output_footprints"][0]["required_source_footprint"] = [[-1.0, -1.0], [561.0, -1.0], [561.0, 561.0], [-1.0, 561.0]]
        lane = {
            "placement_proposal": primary,
            "alternative_placement_proposals": [runner],
            "conditional_proposal_placement_id": None,
            "independent_phase_review": None,
            "common_h_output": None,
            "source_native_size_review": None,
            "fixed_window_center_review": None,
        }
        labels = _retained_placement_gold_labels(record, lane)
        self.assertEqual([item["geometry_conformance"] for item in labels], ["safe", "safe"])
        self.assertTrue(all(item["frame_diagnostics"][0]["physical_frame_id"] for item in labels))
        analysis = {
            "sample_id": "retained-set", "count": 1,
            "source_sha256": "a" * 64, "cohort_role": "nominal",
            "retained_placement_scope": RETAINED_PLACEMENT_SCOPE,
            "retained_placement_gold_labels": labels,
            "decision_status": "needs_review", "placement_failure_gap": "phase_placement_ambiguous",
            "phase_failure_kind": "discrete_phase_ambiguous", "cross_failure_kind": None,
        }
        summary = _retained_placement_summary([analysis])
        self.assertEqual(summary["task_set_state_counts"], {"multiple_safe": 1})
        self.assertEqual(summary["safe_with_placement_ambiguity_task_ids"], ["retained-set"])
        conditional = typed_read_model(retained_proposal_fixture("conditional"))
        _add_fixed_size_metadata(conditional["output_footprints"][0])
        conditional["output_footprints"][0]["required_source_footprint"] = gold
        three_labels = _retained_placement_gold_labels(record, {
            **lane, "alternative_placement_proposals": [runner, conditional],
            "conditional_proposal_placement_id": conditional["placement_id"],
        })
        self.assertEqual([item["role"] for item in three_labels], ["primary", "runner", "conditional"])
        self.assertEqual([item["geometry_conformance"] for item in three_labels], ["safe"] * 3)
        self.assertEqual(_retained_placement_summary([
            {**analysis, "retained_placement_gold_labels": three_labels},
        ])["task_set_state_counts"], {"multiple_safe": 1})
        for role in ("nominal", "challenge"):
            self.assertEqual(_retained_placement_gold_labels({**record, "cohort_role": role}, lane), labels)
        analysis["placement_failure_gap"] = "direct_use_budget_exhausted"
        self.assertEqual(_retained_placement_summary([analysis])["safe_with_placement_ambiguity_task_ids"], [])
        analysis.update(placement_failure_gap="placement_unresolved", cross_failure_kind="pair_support_unavailable")
        self.assertEqual(_retained_placement_summary([analysis])["safe_with_placement_ambiguity_task_ids"], [])
        analysis["cross_failure_kind"] = "non_equivalent_fits"
        self.assertEqual(_retained_placement_summary([analysis])["safe_with_placement_ambiguity_task_ids"], ["retained-set"])
        primary["output_footprints"][0]["required_source_footprint"] = [[10.0, 0.0], [560.0, 0.0], [560.0, 560.0], [10.0, 560.0]]
        runner.update(typed_read_model(retained_proposal_fixture("runner", generated=False)))
        analysis["retained_placement_gold_labels"] = _retained_placement_gold_labels(record, lane)
        summary = _retained_placement_summary([analysis])
        self.assertEqual(summary["task_set_state_counts"], {"unknown_with_unavailable": 1})
        self.assertEqual(summary["placement_label_counts"], {"not_available": 1, "unsafe": 1})
        lane["alternative_placement_proposals"] = []
        analysis["retained_placement_gold_labels"] = _retained_placement_gold_labels(record, lane)
        self.assertEqual(_retained_placement_summary([analysis])["task_set_state_counts"], {"all_retained_unsafe": 1})
        analysis["retained_placement_gold_labels"][0]["generation_state"] = "unavailable"
        with self.assertRaisesRegex(ValueError, "invalid retained placement gold label"):
            _retained_placement_summary([analysis])

    def test_orientation_eight_gold_is_compared_in_canonical_space(self) -> None:
        canonical = [
            [20.0, 10.0],
            [580.0, 10.0],
            [580.0, 90.0],
            [20.0, 90.0],
        ]
        record = {
            "sample_id": "orientation-eight-proposal",
            "format_id": "120-66",
            "confirmed_geometry": _orientation_eight_directional_geometry(),
        }
        report = {
            "photo_geometry": {
                "source_placement_proposal": {"state": "generated", "placement_ids": ["primary"]},
                "lanes": [
                    {
                        "placement_proposal": {
                            "placement_id": "primary", "state": "generated",
                            "output_footprints": [_output(canonical)]
                        },
                        "alternative_placement_proposals": [],
                        "output_footprints": [_output(canonical)],
                    }
                ],
            }
        }

        self.assertTrue(validate_proposal_coverage(record, report))
        diagnostics = gold_frame_diagnostics(record, report)
        self.assertEqual(diagnostics[0]["inward_failure_sides"], [])
        self.assertNotIn("outward_budget_failure_sides", diagnostics[0])
        self.assertNotIn("outward_limit_px_by_side", diagnostics[0])
        for value in diagnostics[0]["expansion_px_by_side"].values():
            self.assertAlmostEqual(value, 0.0)

    def test_orientation_eight_inward_cut_still_fails(self) -> None:
        record = {
            "sample_id": "orientation-eight-cut",
            "format_id": "120-66",
            "confirmed_geometry": _orientation_eight_directional_geometry(),
        }
        report = {
            "photo_geometry": {
                "source_placement_proposal": {"state": "generated", "placement_ids": ["primary"]},
                "lanes": [
                    {
                        "placement_proposal": {
                            "placement_id": "primary", "state": "generated",
                            "output_footprints": [
                                _output(
                                    [
                                        [20.0, 10.0],
                                        [580.0, 10.0],
                                        [580.0, 89.0],
                                        [20.0, 89.0],
                                    ]
                                )
                            ]
                        },
                        "alternative_placement_proposals": [],
                    }
                ],
            }
        }

        with self.assertRaisesRegex(
            ValueError,
            "proposal crosses user-confirmed inward baseline",
        ):
            validate_proposal_coverage(record, report)

    def test_unsafe_review_proposal_remains_visible_to_gold(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        record = {
            "sample_id": "proposal-cut",
            "format_id": "120-66",
            "confirmed_geometry": _directional_geometry(gold),
        }
        report = {
            "photo_geometry": {
                "source_placement_proposal": {"state": "generated", "placement_ids": ["primary"]},
                "lanes": [
                    {
                        "placement_proposal": {
                            "placement_id": "primary", "state": "generated",
                            "output_footprints": [
                                _output(
                                    [
                                        [0.0, 0.0],
                                        [560.0, 0.0],
                                        [560.0, 559.0],
                                        [0.0, 559.0],
                                    ]
                                )
                            ]
                        },
                        "alternative_placement_proposals": [],
                    }
                ]
            }
        }

        with self.assertRaisesRegex(
            ValueError,
            "proposal crosses user-confirmed inward baseline",
        ):
            validate_proposal_coverage(record, report)

    def test_source_incomplete_lane_proposals_do_not_form_gold_geometry(
        self,
    ) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        record = {
            "sample_id": "source-proposal-unavailable",
            "format_id": "120-66",
            "confirmed_geometry": _directional_geometry(gold),
        }
        report = {
            "photo_geometry": {
                "source_placement_proposal": {"state": "unavailable"},
                "lanes": [
                    {
                        "placement_proposal": {
                            "output_footprints": [_output(gold)]
                        }
                    }
                ],
            }
        }

        self.assertFalse(validate_proposal_coverage(record, report))

    def test_subpixel_corner_inset_crosses_the_inward_baseline(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        corner_local = [
            [0.0, -1.0],
            [560.0, 0.004],
            [560.0, 559.996],
            [0.0, 561.0],
        ]

        self.assertEqual(
            ordered_gold_mapping(
                [_frame(gold)],
                [_output(corner_local)],
                "horizontal",
            ),
            (),
        )

    def test_continuous_edge_inset_is_not_corner_local(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        bottom_inset = [
            [0.0, 0.0],
            [560.0, 0.0],
            [560.0, 559.0],
            [0.0, 559.0],
        ]

        self.assertEqual(
            ordered_gold_mapping(
                [_frame(gold)],
                [_output(bottom_inset)],
                "horizontal",
            ),
            (),
        )

    def test_corner_inset_is_rejected(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]
        large_corner_cut = [
            [0.0, -5.0],
            [560.0, 0.1],
            [560.0, 559.9],
            [0.0, 565.0],
        ]

        self.assertEqual(
            ordered_gold_mapping(
                [_frame(gold)],
                [_output(large_corner_cut)],
                "horizontal",
            ),
            (),
        )

    def test_five_percent_outward_envelope_is_direct_use(self) -> None:
        gold = [[100.0, 100.0], [660.0, 100.0], [660.0, 660.0], [100.0, 660.0]]
        five_percent = [[72.0, 72.0], [688.0, 72.0], [688.0, 688.0], [72.0, 688.0]]
        record = {
            "sample_id": "five-percent",
            "confirmed_geometry": _directional_geometry(gold),
        }
        report = {
            "output": {
                "finalization": {
                    "output_footprints": [_output(five_percent)],
                }
            }
        }

        validate_approved_geometry(record, report)

    def test_enclosing_height_expansion_is_non_blocking_diagnostic(
        self,
    ) -> None:
        gold = [[100.0, 100.0], [660.0, 100.0], [660.0, 660.0], [100.0, 660.0]]
        one_sided_ten_percent = [
            [100.0, 44.0],
            [660.0, 44.0],
            [660.0, 660.0],
            [100.0, 660.0],
        ]
        record = {
            "sample_id": "one-sided-ten-percent",
            "confirmed_geometry": _directional_geometry(gold),
        }
        output = _output(one_sided_ten_percent)
        output["envelope"] = {"boundary_use": "enclosing_support_pair"}
        report = {
            "photo_geometry": {"lanes": [{"output_footprints": [output]}]},
            "output": {"finalization": {"output_footprints": [output]}},
        }

        validate_approved_geometry(record, report)
        diagnostics, = gold_frame_diagnostics(record, report)
        self.assertGreater(diagnostics["expansion_px_by_side"]["cross_low"], 0.0)
        self.assertNotIn("outward_budget_failure_sides", diagnostics)
        self.assertNotIn("outward_limit_px_by_side", diagnostics)

    def test_extra_output_is_not_a_valid_gold_mapping(self) -> None:
        gold = [[0.0, 0.0], [560.0, 0.0], [560.0, 560.0], [0.0, 560.0]]

        self.assertEqual(
            ordered_gold_mapping(
                [_frame(gold)],
                [_output(gold), _output(gold)],
                "horizontal",
            ),
            (),
        )

    def test_blank_slot_keeps_runtime_ordinal_without_requiring_gold_geometry(
        self,
    ) -> None:
        slot_polygons = [
            [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]],
            [[20.0, 0.0], [30.0, 0.0], [30.0, 10.0], [20.0, 10.0]],
            [[40.0, 0.0], [50.0, 0.0], [50.0, 10.0], [40.0, 10.0]],
        ]
        for blank_ordinal in (1, 2, 3):
            with self.subTest(blank_ordinal=blank_ordinal):
                boundary_pool = []
                slots = []
                frames = []
                for ordinal, polygon in enumerate(slot_polygons, start=1):
                    if ordinal == blank_ordinal:
                        slots.append(
                            {
                                "ordinal": ordinal,
                                "slot_kind": "blank_exposure",
                                "reference_geometry": {"kind": "not_applicable"},
                            }
                        )
                        continue
                    start_id = f"B{ordinal:02d}S"
                    end_id = f"B{ordinal:02d}E"
                    boundary_pool.extend(
                        (
                            _basis_line(
                                start_id,
                                "directly_visible",
                                [polygon[0], polygon[3]],
                            ),
                            _basis_line(
                                end_id,
                                "directly_visible",
                                [polygon[1], polygon[2]],
                            ),
                        )
                    )
                    slots.append(
                        {
                            "ordinal": ordinal,
                            "slot_kind": "image",
                            "reference_geometry": {
                                "kind": "boundary_pair",
                                "start_boundary_id": start_id,
                                "end_boundary_id": end_id,
                            },
                        }
                    )
                    frames.append(
                        {
                            "frame_index": ordinal,
                            "polygon_source_pixel_center_coordinates": polygon,
                        }
                    )
                geometry = {
                    "strip_orientation": "horizontal",
                    "shared_edges": [
                        _basis_line(
                            "E1", "directly_visible", [[0.0, 0.0], [50.0, 0.0]]
                        ),
                        _basis_line(
                            "E2", "directly_visible", [[0.0, 10.0], [50.0, 10.0]]
                        ),
                    ],
                    "boundary_pool": boundary_pool,
                    "slots": slots,
                    "frames": frames,
                }
                outputs = [_output(polygon) for polygon in slot_polygons]
                record = {
                    "sample_id": f"blank-{blank_ordinal}",
                    "confirmed_geometry": geometry,
                }
                report = {
                    "photo_geometry": {"lanes": [{"output_footprints": outputs}]},
                    "output": {"finalization": {"output_footprints": outputs}},
                }

                self.assertTrue(validate_selected_candidate_coverage(record, report))
                validate_approved_geometry(record, report)


if __name__ == "__main__":
    unittest.main()
