from __future__ import annotations

from dataclasses import fields, replace
import math
import unittest
from unittest import mock

import numpy as np

from x5crop.configuration.registry import get_detection_configuration
from x5crop.configuration.scan_canvas import ScanCanvasDetectionConfiguration
from tools.tests.source_scale_fixture_support import shared_source_geometry
from x5crop.detection.evidence.scan_canvas import (
    ScanCanvasOutcome,
    observe_scan_canvas,
)
from x5crop.detection.evidence.content_occupancy import _cell_means, observe_content_occupancy
from x5crop.detection.evidence.content_occupancy_model import (
    ContentOccupancyObservation,
    ContentOccupancyObservationSet,
)
from x5crop.detection.gate_checks import GateGap
from x5crop.detection.pipeline import choose_detection
from x5crop.detection.photo_geometry.corridors import (
    build_top_bottom_search_corridors,
)
from x5crop.detection.photo_geometry.coarse_strip_support import (
    CoarseAxisSupport,
    CoarseStripSupport,
    CoarseStripSupportReceipt,
    CoarseSupportAuthority,
)
from x5crop.detection.photo_geometry.coarse_enclosing_model import (
    CoarseEnclosingResolution,
    CoarseEnclosingResolutionFailureKind,
)
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_measurement_plan import (
    compile_template_measurement_plan,
)
from x5crop.detection.photo_geometry.template_model import (
    generic_separator_gap_interval_px,
)
from x5crop.detection.photo_geometry.model import (
    BoundaryRole,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC,
)
from x5crop.detection.workspace import prepare_detection_workspace
from x5crop.detection.source_core import (
    SourceLaneEvidence,
)
from x5crop.domain import (
    Box,
    EvidenceState,
    FiniteInterval,
    PositiveInterval,
)
from x5crop.formats import (
    APERTURE_COMPATIBILITY_SPEC,
    FORMAT_CHOICES,
    format_spec,
)
from x5crop.formats.scan_canvas import (
    SCAN_CANVAS_PHYSICAL_SPECS,
    ScanCanvasPhysicalSpec,
    scan_canvas_specs_for_format,
)
from x5crop.io.model import ImageProfile, TiffMetadata
from x5crop.io.orientation import orientation_mapping
from x5crop.image.gray import BaseGrayParameters, make_base_gray_u8


def product_rgb_input(gray: np.ndarray) -> tuple[np.ndarray, ImageProfile]:
    pixels = np.repeat(gray[..., None], 3, axis=2).astype(np.uint16) * 257
    return pixels, ImageProfile(
        shape=pixels.shape,
        dtype="uint16",
        axes="YXS",
        photometric="RGB",
        compression="NONE",
        sample_format=None,
        bits_per_sample=(16, 16, 16),
        samples_per_pixel=3,
        planar_config="CONTIG",
        resolution=None,
        resolution_unit=None,
        icc_profile=None,
        metadata=TiffMetadata(None, None, None, ()),
        orientation=orientation_mapping(1, gray.shape[1], gray.shape[0]),
    )


class PhysicalAuthorityContractTest(unittest.TestCase):
    def test_generic_separator_gap_has_one_search_prior_owner(self) -> None:
        self.assertEqual(
            generic_separator_gap_interval_px(
                PositiveInterval(100.0, 110.0)
            ),
            FiniteInterval(2.0, 22.0),
        )

    def test_every_public_format_builds_one_matching_configuration(self) -> None:
        for format_id in FORMAT_CHOICES:
            with self.subTest(format_id=format_id):
                configuration = get_detection_configuration(format_id)
                self.assertEqual(configuration.physical_spec.format_id, format_id)
                self.assertTrue(configuration.scan_canvas.profiles)

    def test_content_subcell_averages_keep_original_column_order_and_precision(self) -> None:
        rng = np.random.default_rng(823)
        raster = rng.integers(0, 256, size=(521, 179), dtype=np.uint8)
        raster[8:, 5] = 255
        raster.flags.writeable = False
        for lane in (raster, raster[:, 5:173], raster.T, raster[:, 5:173].T, raster[::2].T,
                     raster.T[::-1], raster.T[:, ::-1], raster[::-1], raster[:, ::-1],
                     raster[:, ::2], raster.astype(np.float32)):
            with self.subTest(strides=lane.strides, dtype=lane.dtype):
                columns = np.array([0, 1, 6, 13, 60, lane.shape[1]])
                rows = np.array([0, 1, 3, 8, lane.shape[0]])
                expected = []
                for start, stop in zip(rows[:-1], rows[1:], strict=True):
                    means = lane[start:stop].mean(axis=0, dtype=np.float64)
                    prefix = np.concatenate(([0.0], means.cumsum()))
                    expected.append(np.diff(prefix[columns]) / np.diff(columns))
                np.testing.assert_array_equal(_cell_means(lane, columns, rows),
                                              np.asarray(expected, dtype=np.float32))

    def test_single_column_in_a_padded_vertical_lane_preserves_exact_sums(self) -> None:
        raster = np.arange(257, dtype=np.uint8).reshape(1, 257)
        lane = raster[:, :256].T
        np.testing.assert_array_equal(
            _cell_means(lane, np.array([0, 1]), np.array([0, 1, 256])),
            np.array([[0.0], [128.0]], dtype=np.float32),
        )

    def test_registered_gray_matches_full_array_reference(self) -> None:
        rng = np.random.default_rng(42)
        yxs = rng.integers(0, 65536, size=(257, 131, 3), dtype=np.uint16)
        params = BaseGrayParameters(maximum_percentile_samples=10_000)

        for source in (yxs, yxs[::-1, ::-1], yxs.transpose(1, 0, 2), np.rot90(yxs),
                       yxs[:, ::-1], np.rot90(yxs, -1), yxs[..., ::-1],
                       yxs.transpose(2, 0, 1).copy().transpose(1, 2, 0)):
            with self.subTest(strides=source.strides):
                rgb = source.astype(np.float32)
                reference = (
                    params.red_weight * rgb[..., 0]
                    + params.green_weight * rgb[..., 1]
                    + params.blue_weight * rgb[..., 2]
                )
                sampled = reference.reshape(-1)[::4]
                lo, hi = np.percentile(
                    sampled,
                    [params.low_percentile, params.high_percentile],
                )
                expected = np.clip(
                    (reference - lo) * (255.0 / (hi - lo)),
                    0,
                    255,
                ).astype(np.uint8)

                result = make_base_gray_u8(source, params)
                np.testing.assert_array_equal(result, expected)
                self.assertTrue(result.flags.c_contiguous)

    def test_design_apertures_count_and_tolerance_are_typed(self) -> None:
        expected = {
            "135": ((36.0, 24.0), 6),
            "135-dual": ((36.0, 24.0), 12),
            "half": ((18.0, 24.0), 12),
            "xpan": ((65.0, 24.0), 3),
            "120-645": ((42.0, 56.0), 4),
            "120-66": ((56.0, 56.0), 3),
            "120-67": ((70.0, 56.0), 3),
        }
        for format_id, values in expected.items():
            spec = format_spec(format_id)
            self.assertEqual(
                ((spec.frame.frame_width_mm, spec.frame.frame_height_mm),),
                values[:-1],
            )
            self.assertEqual(spec.maximum_full_count, values[-1])
            self.assertFalse(hasattr(spec, "partial_mode_supported"))
            width_minimum, width_maximum = spec.frame.width_factor_bounds
            height_minimum, height_maximum = spec.frame.height_factor_bounds
            self.assertLessEqual(width_minimum, 1.0)
            self.assertGreaterEqual(width_maximum, 1.0)
            self.assertLessEqual(height_minimum, 1.0)
            self.assertGreaterEqual(height_maximum, 1.0)
            self.assertAlmostEqual(
                (1.0 - width_minimum) * spec.frame.frame_width_mm,
                APERTURE_COMPATIBILITY_SPEC.width.guard_mm(
                    spec.frame.frame_width_mm
                ),
            )
            self.assertAlmostEqual(
                (1.0 - height_minimum) * spec.frame.frame_height_mm,
                APERTURE_COMPATIBILITY_SPEC.height.guard_mm(
                    spec.frame.frame_height_mm
                ),
            )
        self.assertEqual(
            APERTURE_COMPATIBILITY_SPEC.width.guard_mm(18.0),
            0.95,
        )
        self.assertAlmostEqual(
            APERTURE_COMPATIBILITY_SPEC.width.guard_mm(70.0),
            1.68,
        )
        self.assertEqual(
            APERTURE_COMPATIBILITY_SPEC.height.guard_mm(24.0),
            0.70,
        )
        self.assertAlmostEqual(
            APERTURE_COMPATIBILITY_SPEC.height.guard_mm(56.0),
            1.008,
        )
        ratio = format_spec("120-66").frame.aperture_aspect_ratio
        self.assertIsNotNone(ratio)
        assert ratio is not None
        guarded = ratio.guarded_bounds(
            nominal_width_mm=56.0,
            nominal_height_mm=56.0,
        )
        self.assertAlmostEqual(
            guarded[0],
            ratio.raw_width_over_height_minimum
            * (1.0 - 0.024)
            / (1.0 + 0.018),
        )
        self.assertAlmostEqual(
            guarded[1],
            ratio.raw_width_over_height_maximum
            * (1.0 + 0.024)
            / (1.0 - 0.018),
        )
        self.assertIsNone(format_spec("xpan").frame.aperture_aspect_ratio)
        self.assertIsNone(format_spec("120-645").frame.aperture_aspect_ratio)
        self.assertIs(
            format_spec("135-dual").frame.aperture_aspect_ratio,
            format_spec("135").frame.aperture_aspect_ratio,
        )

    def test_source_geometry_propagates_shared_scale_and_tolerance(
        self,
    ) -> None:
        spec = format_spec("135")
        geometry = shared_source_geometry(
            spec.frame,
            width_scale_px_per_mm=PositiveInterval(10.0, 11.0),
            height_scale_px_per_mm=PositiveInterval(9.0, 10.0),
        )
        width = geometry.width_state.extent_projection_px()
        height = geometry.height_state.extent_projection_px()
        self.assertAlmostEqual(width.minimum, 350.5)
        self.assertAlmostEqual(width.maximum, 369.5)
        self.assertAlmostEqual(height.minimum, 233.0)
        self.assertAlmostEqual(height.maximum, 247.0)
        self.assertFalse(
            hasattr(
                PHOTO_BOUNDARY_MEASUREMENT_SPEC,
                "dimension_search_allowance_mm",
            )
        )
        self.assertEqual(
            PHOTO_BOUNDARY_MEASUREMENT_SPEC
            .angle_endpoint_uncertainty_multiplier,
            2.0,
        )

    def test_scan_canvas_is_the_only_scale_owner_with_typed_interval(
        self,
    ) -> None:
        profile = ScanCanvasPhysicalSpec(
            "only",
            short_axis_mm=10.0,
            long_axis_mm=50.0,
        )
        scan_configuration = ScanCanvasDetectionConfiguration((profile,))
        evidence = observe_scan_canvas(
            500,
            100,
            "horizontal",
            scan_configuration,
        )
        self.assertEqual(evidence.outcome, ScanCanvasOutcome.SUPPORTED)
        assert evidence.axis_scales is not None
        self.assertEqual(evidence.axis_scales.width_axis_px_per_mm, PositiveInterval.exact(500.0/50.0))
        self.assertEqual(evidence.axis_scales.height_axis_px_per_mm, PositiveInterval.exact(100.0/10.0))
        self.assertEqual(evidence.axis_scales.scale_height_over_width, PositiveInterval.exact(1.0))
        match_scale = evidence.matches[0].shared_scale_px_per_mm
        self.assertGreater(match_scale.maximum - match_scale.minimum, 0.0)
        self.assertEqual(
            tuple(item.name for item in fields(SourceLaneEvidence)),
            ("domain", "scan_canvas"),
        )

    def test_scan_canvas_chooses_nearest_compatible_physical_profile(
        self,
    ) -> None:
        configuration = get_detection_configuration(
            "120-66",
            3,
        )
        evidence = observe_scan_canvas(
            9899,
            2797,
            "vertical",
            configuration.scan_canvas,
        )

        self.assertEqual(evidence.outcome, ScanCanvasOutcome.SUPPORTED)
        self.assertGreater(len(evidence.matches), 1)
        assert evidence.selected_profile is not None
        self.assertEqual(
            evidence.selected_profile.profile_id,
            "120_wide_224_5",
        )
        self.assertEqual(
            evidence.selected_profile.profile_id,
            min(
                evidence.matches,
                key=lambda item: (
                    item.aspect_error_ratio,
                    item.profile.profile_id,
                ),
            ).profile.profile_id,
        )

    def test_holder_catalog_is_not_filtered_by_requested_count(self) -> None:
        self.assertEqual(len(SCAN_CANVAS_PHYSICAL_SPECS), 7)
        self.assertIn(
            "120_wide_188_5",
            tuple(
                item.profile_id
                for item in scan_canvas_specs_for_format("120-67")
            ),
        )

    def test_holder_match_precedes_full_count_resolution(self) -> None:
        configuration = get_detection_configuration("120-67")
        pixels, profile = product_rgb_input(
            np.zeros((1000, 2972), dtype=np.uint8)
        )
        workspace = prepare_detection_workspace(
            pixels,
            profile,
            "horizontal",
            configuration,
        )
        holder = workspace.source_core.matched_holder
        resolved = workspace.source_core.resolved_slot_count
        assert holder is not None and resolved is not None
        self.assertEqual(holder.profile.profile_id, "120_wide_188_5")
        self.assertEqual(holder.full_count, 2)
        self.assertEqual(resolved.output_count, 2)
        self.assertEqual(resolved.authority.value, "matched_holder_default_count")

    def test_dual_explicit_nondefault_count_is_typed_review_without_lane_guess(
        self,
    ) -> None:
        configuration = get_detection_configuration("135-dual", 10)
        pixels, profile = product_rgb_input(
            np.zeros((634, 2320), dtype=np.uint8)
        )
        workspace = prepare_detection_workspace(
            pixels,
            profile,
            "horizontal",
            configuration,
        )
        resolved = workspace.source_core.resolved_slot_count
        assert resolved is not None
        self.assertEqual(resolved.output_count, 10)
        self.assertIn(
            "unsupported_dual_count",
            workspace.source_core.incomplete_reasons,
        )
        candidate = choose_detection(workspace, configuration)
        output_slot_check = next(
            item
            for item in candidate.gate.checks
            if item.code == "output_slot_count"
        )
        self.assertEqual(output_slot_check.gap, GateGap.UNSUPPORTED_DUAL_COUNT)
        self.assertIsNone(candidate.geometry.resolved_output_slots)
        self.assertEqual(candidate.geometry.lane_reconstructions, ())

    def test_content_occupancy_is_candidate_independent_and_deterministic(
        self,
    ) -> None:
        configuration = get_detection_configuration("135")
        gray = np.zeros((100, 720), dtype=np.uint8)
        rows, columns = np.indices((60, 60))
        gray[20:80, 300:360] = (
            ((rows // 3 + columns // 3) % 2) * 255
        ).astype(np.uint8)
        pixels, profile = product_rgb_input(gray)
        first = prepare_detection_workspace(
            pixels,
            profile,
            "horizontal",
            configuration,
        ).source_core.content_occupancy[0]
        with mock.patch(
            "x5crop.detection.workspace.observe_content_occupancy",
            wraps=observe_content_occupancy,
        ) as measured:
            vertical_pixels, vertical_profile = product_rgb_input(gray.T)
            vertical = prepare_detection_workspace(
                vertical_pixels, vertical_profile, "vertical", configuration,
            )
        values = measured.call_args.args[0]
        self.assertTrue(np.shares_memory(values, vertical.source_gray))
        self.assertEqual(
            vertical.source_core.content_occupancy[0],
            observe_content_occupancy(
                np.ascontiguousarray(values), **measured.call_args.kwargs,
            ),
        )
        second = prepare_detection_workspace(
            pixels, profile, "horizontal", configuration,
        ).source_core.content_occupancy[0]
        self.assertTrue(first.observations)
        self.assertEqual(first, second)
        self.assertEqual(
            tuple(item.name for item in fields(ContentOccupancyObservation)),
            (
                "observation_id",
                "lane_id",
                "source_box",
                "source_cells",
                "reliability",
            ),
        )

    def test_content_measurement_does_not_promote_a_single_edge(self) -> None:
        pixels = np.zeros((85, 85), dtype=np.uint8)
        pixels[:, 51:] = 200
        observations = observe_content_occupancy(
            pixels,
            lane_id="lane:0",
            lane_work_box=Box(0, 0, 85, 85),
            layout="horizontal",
            long_step_px=17,
            cross_step_px=17,
        )
        self.assertFalse(observations.observations)
        self.assertEqual(observations.occupied_cell_count, 0)
        self.assertEqual(
            tuple(item.name for item in fields(ContentOccupancyObservationSet)),
            (
                "lane_id",
                "observations",
                "long_step_px",
                "cross_step_px",
                "long_sample_count",
                "cross_sample_count",
                "occupied_cell_count",
                "long_support_depth_px",
                "cross_support_depth_px",
            ),
        )

    def test_content_measurement_does_not_spread_texture_across_photo_edge(
        self,
    ) -> None:
        pixels = np.zeros((102, 102), dtype=np.uint8)
        rows, columns = np.indices((51, 102))
        pixels[51:, :] = (
            ((rows // 3 + columns // 3) % 2) * 255
        ).astype(np.uint8)
        observations = observe_content_occupancy(
            pixels,
            lane_id="lane:0",
            lane_work_box=Box(0, 0, 102, 102),
            layout="horizontal",
            long_step_px=17,
            cross_step_px=17,
        )
        self.assertTrue(observations.observations)
        self.assertTrue(
            all(
                cell.top >= 51
                for observation in observations.observations
                for cell in observation.source_cells
            )
        )

    def test_competing_holder_counts_remain_unresolved(self) -> None:
        configuration = get_detection_configuration("120-67")
        same_aspect_profiles = (
            ScanCanvasPhysicalSpec("120_standard", 60.0, 180.0),
            ScanCanvasPhysicalSpec("120_wide_188_5", 60.0, 180.0),
        )
        configuration = replace(
            configuration,
            scan_canvas=ScanCanvasDetectionConfiguration(same_aspect_profiles),
        )
        pixels, profile = product_rgb_input(
            np.zeros((100, 300), dtype=np.uint8)
        )
        workspace = prepare_detection_workspace(
            pixels,
            profile,
            "horizontal",
            configuration,
        )
        self.assertIsNone(workspace.source_core.matched_holder)
        self.assertIsNone(workspace.source_core.resolved_slot_count)
        self.assertIn(
            "holder_full_count_unresolved",
            workspace.source_core.incomplete_reasons,
        )
        candidate = choose_detection(workspace, configuration)
        self.assertEqual(
            candidate.gate.checks[0].gap,
            GateGap.HOLDER_FULL_COUNT_UNRESOLVED,
        )
        explicit = get_detection_configuration("120-67", 2)
        self.assertEqual(explicit.count_request.user_count, 2)
        self.assertIn(
            "120_wide_188_5",
            tuple(item.profile_id for item in explicit.scan_canvas.profiles),
        )

    def test_top_bottom_corridor_has_narrow_core_and_complete_halo(
        self,
    ) -> None:
        configuration = get_detection_configuration(
            "135",
        )
        pixels, profile = product_rgb_input(
            np.zeros((100, 720), dtype=np.uint8)
        )
        workspace = prepare_detection_workspace(
            pixels,
            profile,
            "horizontal",
            configuration,
        )
        lane = workspace.source_core.lanes[0]
        scan = lane.scan_canvas
        assert scan.axis_scales is not None
        aperture = configuration.physical_spec.frame
        plan = compile_template_measurement_plan(
            format_spec=configuration.physical_spec,
            frame_spec=aperture,
            count=6,
            full_count=6,
            holder_full_count=6,
            lane_authority=lane.domain,
            layout="horizontal",
            scale_authority=scan.axis_scales,
        )
        top, bottom = build_top_bottom_search_corridors(
            lane,
            layout="horizontal",
            measurement_plan=plan,
            coarse_support=CoarseStripSupport(
                lane.domain.lane_id,
                CoarseAxisSupport(
                    FiniteInterval(0.0, 719.0),
                    None,
                    CoarseSupportAuthority.HOLDER_CONSERVATIVE,
                    (),
                ),
                CoarseAxisSupport(
                    FiniteInterval(0.0, 99.0),
                    None,
                    CoarseSupportAuthority.HOLDER_CONSERVATIVE,
                    (),
                ),
                None,
                None,
                CoarseEnclosingResolution(
                    state=EvidenceState.UNAVAILABLE,
                    candidates=(),
                    selected_candidate=None,
                    failure_kind=(
                        CoarseEnclosingResolutionFailureKind.PAIR_UNAVAILABLE
                    ),
                ),
                CoarseStripSupportReceipt(2, 0, 0, 0, 0, 2, 0),
            ),
        )
        self.assertEqual((top.role, bottom.role), (
            BoundaryRole.TOP,
            BoundaryRole.BOTTOM,
        ))
        self.assertEqual(top.trace_positions_px, bottom.trace_positions_px)
        self.assertGreater(top.measurement_halo_px, 0)
        for corridor in (top, bottom):
            self.assertTrue(
                all(
                    measurement.minimum <= core.minimum
                    and measurement.maximum >= core.maximum
                    for core, measurement in zip(
                        corridor.core_intervals_px,
                        corridor.measurement_intervals_px,
                        strict=True,
                    )
                )
            )


if __name__ == "__main__":
    unittest.main()
