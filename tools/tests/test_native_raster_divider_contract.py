"""Independent raster rails must close the whole measured material divider."""

from dataclasses import dataclass, replace
from hashlib import sha256
import math
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.native_aperture_raster import (
    _divider_plan, _measure_scene_cells, _project_raster, _registered_width_face_plans,
)
from x5crop.detection.photo_geometry.template_photo_support import native_sequence_projection
from x5crop.detection.photo_geometry.native_raster_raw_guards import plan_original_single_face_guard
from x5crop.detection.photo_geometry.native_aperture_terminals import TerminalReadPlan
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage
from x5crop.detection.photo_geometry.native_connected_optical_terminals import (
    ConnectedOpticalTerminalRead, ConnectedTerminalExteriorFace, apply_connected_exterior_terminals,
)
from x5crop.detection.photo_geometry.native_guarded_exterior import (
    GuardedMeasuredTerminalFront, guarded_exterior_edge_plans, guarded_exterior_read, observe_guarded_exterior_read,
)
from x5crop.detection.photo_geometry.native_connected_divider_ordinals import GuardedDividerEvidenceWork
from x5crop.detection.photo_geometry.native_guarded_divider_width import _registered_face
from x5crop.detection.photo_geometry.native_guarded_scene_aperture import _scene_reaches
from x5crop.detection.photo_geometry.native_guarded_scene_rays import (
    GuardedSceneRay, _read_scene_ray, refute_same_trace_scene_role, refuted_same_trace_compartment_sites,
)
from x5crop.detection.photo_geometry.native_guarded_material_faces import (
    GuardedDividerFaceAttempt, GuardedMaterialFaceRead, GuardedMaterialFacePlan,
    confirmed_raster_faces, guarded_material_face_plans,
)
from x5crop.detection.photo_geometry.native_material_compartments import (
    observe_material_compartments, observe_material_partition,
)
from x5crop.detection.photo_geometry.native_material_direct_rails import (
    NativeRasterDividerCertificate, NativeRasterPlanAttempt, evaluate_guarded_stock_color,
    extend_measured_material_at_traces, guarded_color_stripes,
    observe_guarded_raster_divider, observe_material_raster_divider,
)
from x5crop.detection.photo_geometry.native_material_face_connection import (
    NativeMaterialFaceSample, _read_guarded_optical_face, verify_guarded_optical_face,
)
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.native_partition_scene_inventory import measure_partition_scene_inventory
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack, _unpack
from x5crop.detection.photo_geometry.native_raster_guarded_partition import (
    _bind_terminal_front, guarded_terminal_palettes, reserve_guarded_terminal_front,
)
from x5crop.detection.photo_geometry.native_source_material_reference import capture_source_exterior_rgb
from x5crop.detection.photo_geometry.native_terminal_stock_protection import TerminalStockProtection
from x5crop.detection.photo_geometry.observation_types import AggregateEdgeResolutionKind, BoundaryEdgeMeasurementBasis

from tools.regression.native_compartment_validation import _replay_raster_mask
from tools.regression.native_optical_compartment_validation import replay_measured_scene_cells


@dataclass(frozen=True)
class _NativeRead:
    first: int
    past: int
    starts: tuple[int, ...]
    stops: tuple[int, ...]


class NativeRasterDividerContractTest(unittest.TestCase):
    _STOCK_BOUNDS = np.concatenate(
        (np.column_stack((np.eye(3), np.full(3, -1200))),
         np.column_stack((-np.eye(3), np.full(3, 800)))),
    )

    def test_raster_matches_every_marginal_and_joint_projection_before_integer_cuts(self):
        width = 91
        pixels = np.empty((180, width, 3), np.uint16)
        left = SimpleNamespace(
            observation_id=ObservationId("left"),
            effective_full_position_interval_px=FiniteInterval(35.5, 36.0),
            full_direction_interval_degrees=None,
            reference_trace_px=37.0,
            physical_line_region=PhysicalLineRegion(
                15.25, ((34.25, -.065), (37.75, .075), (37.5, -.012))),
        )
        right = SimpleNamespace(
            observation_id=ObservationId("right"),
            effective_full_position_interval_px=FiniteInterval(65.0, 65.5),
            full_direction_interval_degrees=FiniteInterval(-1.75, 3.0),
            reference_trace_px=40.0, physical_line_region=None,
        )
        def reference(edge):
            guard = SPEC.maximum_measurable_line_angle_degrees
            return tuple(native_sequence_projection(
                edge.effective_full_position_interval_px,
                edge.full_direction_interval_degrees or FiniteInterval(-guard, guard),
                edge.reference_trace_px, edge.physical_line_region, FiniteInterval.exact(trace),
            ) for trace in range(width))
        first, second = reference(left), reference(right)
        for edge, expected in ((left, first), (right, second)):
            low, high = _project_raster(edge, width)
            np.testing.assert_array_equal(low, [value.minimum for value in expected])
            np.testing.assert_array_equal(high, [value.maximum for value in expected])
        gap = 22.5
        for edges, direction, expected in (
            ((left, right), 1, [(math.floor(a.maximum)+1, math.ceil(b.minimum))
                                for a, b in zip(first, second, strict=True)]),
            ((left,), 1, [(math.ceil(a.maximum-gap), math.ceil(a.minimum)) for a in first]),
            ((right,), -1, [(math.floor(b.maximum)+1, math.floor(b.minimum+gap)+1) for b in second]),
        ):
            budget = self._budget()
            plan = _divider_plan(pixels, edges, None, [], direction=direction,
                                 maximum_material_gap=gap, work_budget=budget)
            self.assertEqual(list(zip(plan.starts, plan.stops, strict=True)), expected)
            terms = sum(1 + (len(edge.physical_line_region.vertices) if edge.physical_line_region else 0)
                        for edge in edges)
            self.assertEqual(budget.steps[0].value_visit_bound, 16 * width * terms)
        right.full_direction_interval_degrees = FiniteInterval(3, 90)
        with self.assertRaises(ValueError):
            _project_raster(right, width)

    def test_single_face_guard_keeps_full_native_span_and_signed_windows(self):
        traces = (3, 21, 57)
        query = SimpleNamespace(trace_positions_px=traces, boundary_axis_scale_px_per_mm=PositiveInterval.exact(80.))
        for polarity in (-1, 1):
            raw = {ObservationId(str(t)): SimpleNamespace(
                polarity=polarity, trace_coordinate_px=t, query_id="q",
                physical_position_interval_px=FiniteInterval(94.5, 95.5),
            ) for t in traces}
            edge = SimpleNamespace(observation_id=ObservationId("original"), transition_ids=tuple(raw),
                measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE, polarity=polarity,
                effective_full_position_interval_px=FiniteInterval(94., 96.), reference_trace_px=11.,
                full_direction_interval_degrees=FiniteInterval(-2., 1.),
                physical_line_region=PhysicalLineRegion(31., ((94., .05), (96., .0625))))
            guard = plan_original_single_face_guard(edge, query, raw, (200, 65), maximum_gap=8.)
            low, high = _project_raster(edge, 65)
            self.assertEqual(guard.read_interval, (math.floor(low.min())-16, math.ceil(high.max())+17))
            self.assertEqual(guard.trace_guards, tuple((t, 94, 104) if polarity < 0 else (t, 86, 96) for t in traces))

    def test_scene_medians_match_strided_original_and_preserve_half_codes(self):
        original = np.random.default_rng(83).integers(0, 65536, (17, 17, 3), dtype=np.uint16)
        original[0, :2] = ((65534, 0, 2), (65535, 1, 4))
        original.setflags(write=False)
        cells = tuple((ObservationId(str(i)), box) for i, box in enumerate((
            Box(0, 0, 2, 1), Box(1, 3, 10, 8), Box(1, 4, 8, 14))))
        for pixels in (original, original.transpose(1, 0, 2), original[::-1, ::-1]):
            observed = []
            _measure_scene_cells(pixels, cells, (0, 3, 7, 12, 16), self._STOCK_BOUNDS,
                                 work_budget=self._budget(), record_colors=observed)
            self.assertEqual(observed, [(b, parent, tuple(np.median(
                pixels[b.top:b.bottom, b.left:b.right].reshape(-1, 3), axis=0)))
                for parent, b in cells])

    def test_partial_edge_needs_scene_on_both_trace_sides_in_its_own_photo(self):
        box = Box(0, 0, 30, 14)
        core = np.zeros((box.height, box.width), dtype=bool)
        core[3, 7] = core[4, 17] = True
        edge = FiniteInterval(8, 9)
        proof = _scene_reaches(core, box, 12, edge, True, 12, .07)
        self.assertEqual((proof.top_scene, proof.bottom_scene), ((3, 7), (4, 17)))
        core[4, 17] = False
        core[10, 17] = True
        self.assertIsNone(_scene_reaches(core, box, 12, edge, True, 12, .07))

    def test_source_partition_reads_every_ambiguous_cell_and_replays_the_fixed_scene_bank(self):
        shape = (104, 40)
        pixels = np.full((*shape, 3), 5000, dtype=np.uint16)
        traces = (3, 8, 14, 19, 25, 31, 36)
        query = SimpleNamespace(boundary_axis=BoundaryAxis.Y, trace_positions_px=traces)
        template = SimpleNamespace(count=2)
        wall = (50, np.ones((4, shape[1]), dtype=bool))
        cells = tuple(Box(x, y, x+1, y+1) for y in (20, 21, 24, 33, 70, 75, 80, 85)
                      for x in (8, 19, 30)) + (Box(8, 49, 9, 52),)
        content = SimpleNamespace(occupied_cell_count=len(cells), observations=(
            SimpleNamespace(observation_id=ObservationId("content:source"), source_cells=cells),))
        ambiguous = cells[-1]
        pixels[ambiguous.top:ambiguous.bottom, ambiguous.left:ambiguous.right] = 1000
        pixels[24, 8] = 1000
        proof = measure_partition_scene_inventory(
            pixels, shape, (wall,), content, query, self._STOCK_BOUNDS, template, self._budget())
        saved, _, final = proof
        self.assertEqual(tuple(row.witness_index for row in saved.geometry.unassigned), (len(cells)-1,))
        self.assertIn(len(cells)-1, saved.measured_indices)
        self.assertGreater(len(saved.measured_indices), 7)
        self.assertLess(len(saved.measured_indices), len(cells))
        self.assertFalse(final.unassigned)
        self.assertEqual(proof, measure_partition_scene_inventory(
            None, shape, (wall,), content, query, self._STOCK_BOUNDS, template, self._budget(),
            replay=saved, replay_colors=replay_measured_scene_cells))
        pixels[ambiguous.top:ambiguous.bottom, ambiguous.left:ambiguous.right] = 5000
        self.assertIsNone(measure_partition_scene_inventory(
            pixels, shape, (wall,), content, query, self._STOCK_BOUNDS, template, self._budget()))
        args = shape, (wall,), content, query, self._STOCK_BOUNDS, template
        proof = measure_partition_scene_inventory(pixels, *args, self._budget(), retain_wall_contacts=True)
        saved, observed, final = proof
        self.assertEqual(saved.shared_wall_cells, ((len(cells)-1, 1),))
        pending, = final.unassigned
        self.assertEqual(observed[pending.witness_index][0], ambiguous)
        self.assertTrue(all(pending.witness_index not in part.witness_indices for part in final.compartments))
        self.assertEqual(final.compartments[0].source_normal_extent_px.maximum, 51.5)
        self.assertEqual(final.compartments[1].source_normal_extent_px.minimum, 48.5)
        self.assertEqual(proof, measure_partition_scene_inventory(None, *args, self._budget(),
            retain_wall_contacts=True, replay=saved, replay_colors=replay_measured_scene_cells))
        with self.assertRaises(ValueError):
            measure_partition_scene_inventory(None, *args, self._budget(), retain_wall_contacts=True,
                replay=replace(saved, shared_wall_cells=()), replay_colors=replay_measured_scene_cells)
        for conflict in (Box(8, 49, 9, 55), Box(8, 51, 9, 53)):
            content.observations[0].source_cells = (*cells[:-1], conflict)
            self.assertIsNone(measure_partition_scene_inventory(pixels, *args, self._budget(), retain_wall_contacts=True))

    def test_blank_centre_finishes_only_the_missing_region_without_repeated_reads(self):
        shape = (104, 40)
        pixels = np.full((*shape, 3), 5000, dtype=np.uint16)
        query = SimpleNamespace(boundary_axis=BoundaryAxis.Y, trace_positions_px=(3, 8, 14, 19, 25, 31, 36))
        template = SimpleNamespace(count=2)
        wall = (50, np.ones((4, shape[1]), dtype=bool))
        cells = tuple(Box(x, y, x+1, y+1) for y in (8, 20, 21, 24, 33, 70, 75, 80, 85)
                      for x in (8, 19, 30))
        content = SimpleNamespace(occupied_cell_count=len(cells), observations=(
            SimpleNamespace(observation_id=ObservationId("content:source"), source_cells=cells),))
        pixels[10:50, 19] = 1000
        args = shape, (wall,), content, query, self._STOCK_BOUNDS, template
        proof = measure_partition_scene_inventory(pixels, *args, self._budget())
        saved, _, _ = proof
        measured = saved.measured_indices
        self.assertEqual(len(measured), len(set(measured)))
        first_centre = {i for i, box in enumerate(cells) if box.top < 50 and box.left == 19}
        self.assertEqual(set(measured), first_centre | {bank[0] for bank in saved.representative_indices})
        self.assertEqual(proof, measure_partition_scene_inventory(
            None, *args, self._budget(), replay=saved, replay_colors=replay_measured_scene_cells))
        with self.assertRaises(ValueError):
            measure_partition_scene_inventory(None, *args, self._budget(),
                replay=replace(saved, measured_indices=measured[:-1]), replay_colors=replay_measured_scene_cells)
        pixels[8, 19] = 1000
        self.assertIsNone(measure_partition_scene_inventory(pixels, *args, self._budget()))

    def _budget(self):
        return NativeCompartmentBudget(
            "source:test", "lane:test",
            available_value_visits=10_000_000,
            persistent_input_bytes=0,
            maximum_temporary_bytes=5_000_000,
        )

    def _pixels(self):
        pixels = np.full((120, 128, 3), 24000, dtype=np.uint16)
        pixels[:, :24] = 65000
        pixels[:, 104:] = 65000
        pixels[50:78, 24:26] = np.array([48000, 16000], dtype=np.uint16)[None, :, None]
        pixels[50:78, 26:102] = 1000
        pixels[50:78, 102:104] = np.array([16000, 48000], dtype=np.uint16)[None, :, None]
        return pixels

    def _measure(self, pixels):
        transverse = pixels.shape[1]
        return observe_material_raster_divider(
            pixels, _NativeRead(50, 78, (50,) * transverse, (78,) * transverse),
            self._STOCK_BOUNDS, (30, 47, 64, 81, 90),
            short_kernel=2, long_kernel=4, work_budget=self._budget(),
        )

    def test_sloping_corridor_preserves_each_column_and_partial_stripe(self):
        pixels = self._pixels()[:, :-1]
        width = pixels.shape[1]
        starts = tuple(50 + x // 13 for x in range(width))
        stops = tuple(68 + x // 12 for x in range(width))
        plan = _NativeRead(50, 78, starts, stops)
        for rgb in (pixels, np.ascontiguousarray(pixels.swapaxes(0, 1)).swapaxes(0, 1)):
            divider = observe_material_raster_divider(
                rgb, plan, self._STOCK_BOUNDS, (30, 47, 64, 81, 90),
                short_kernel=2, long_kernel=4, work_budget=self._budget())
            self.assertIsNotNone(divider)
            columns = np.arange(width)
            rows = np.arange(50, 78)[:, None]
            expected = (rows >= starts) & (rows < stops) & (columns >= 26) & (columns < 102)
            np.testing.assert_array_equal(divider.material, expected)

    def test_divider_requires_both_local_raster_connections(self):
        pixels = self._pixels()
        divider = self._measure(pixels)
        self.assertIsNotNone(divider)
        self.assertEqual(tuple(join.side_increasing for join in divider.joins), (False, True))
        self.assertTrue(divider.mask[:, 0].any())
        self.assertTrue(divider.mask[:, -1].any())
        self.assertFalse(divider.material[:, 0].any())
        self.assertFalse(divider.material[:, -1].any())

        pixels[50:78, 95:102] = 18000
        self.assertIsNone(self._measure(pixels))

    def test_guarded_optical_face_replays_the_neighboring_source_column(self):
        pixels = np.full((120, 17, 3), 24000, dtype=np.uint16)
        pixels[50:87, 9:12] = 1000
        material = np.zeros(pixels.shape[:2], dtype=bool)
        material[50:87, 9:12] = True
        guard = SimpleNamespace(first=40, material=material[40:90])
        query = SimpleNamespace(boundary_axis_scale_px_per_mm=PositiveInterval(86.0, 86.0))
        gap = SPEC.transition_gap_px(86.0)
        windows = SPEC.local_window_px(86.0), SPEC.broad_material_window_px(86.0)
        references = ((1, self._STOCK_BOUNDS), (2, self._STOCK_BOUNDS))
        raw_position = FiniteInterval(48.5, 50.5)
        region = PhysicalLineRegion(8.0, ((49.5, 0.0),))
        observed, contrast, captured = _read_guarded_optical_face(
            pixels, guard, 8, raw_position, region, references, gap, windows, increasing_side_dark=True)
        self.assertEqual((captured.source_column, captured.cut), (9, 50))
        self.assertEqual(observed, FiniteInterval(48.5, 50.5))
        reference_records = tuple(SimpleNamespace(radius_px=radius, planes=planes) for radius, planes in references)
        sample = NativeMaterialFaceSample(8, (ObservationId("source:peak"),), observed, contrast, captured)

        def verified(candidate, candidate_guard=guard, candidate_region=region):
            return verify_guarded_optical_face(candidate, candidate_guard, raw_position, candidate_region,
                                               reference_records, query, increasing_side_dark=True)

        self.assertTrue(verified(sample))
        self.assertFalse(verified(replace(sample, optical_read=replace(captured, source_column=10))))
        self.assertFalse(verified(replace(sample, optical_read=replace(
            captured, original_rgb_hex="0" * len(captured.original_rgb_hex)))))
        self.assertFalse(verified(sample, SimpleNamespace(first=40, material=np.zeros_like(guard.material))))
        self.assertFalse(verified(sample, candidate_region=PhysicalLineRegion(8.0, ((46.0, 0.0),))))

    def test_peak_guard_preserves_each_facets_own_roundoff_and_whole_block_charge(self):
        # First tile passes the coarse guard but neither facet is near its
        # own boundary. Two further tiles touch opposite closed endpoints.
        pixels = np.zeros((3, 69, 3), dtype=np.uint16)
        pixels[..., 0] = 98
        pixels[:, 32:64, 1] = 96
        pixels[:, 64:, 1] = 104
        possible = np.ones(pixels.shape[:2], dtype=bool)
        possible[1, 20:] = False
        planes = np.eye(3)[:2]
        bias, limits = np.array([-100., -100.]), np.array([1., 4.])
        prepared = possible, planes, bias, limits
        for sparse in (False, True):
            stripes = guarded_color_stripes(possible, per_pixel=sparse)
            budget = self._budget()
            _, dark, columns = evaluate_guarded_stock_color(
                pixels, prepared, stripes, work_budget=budget, temporary=4096)
            self.assertEqual(columns, (32, 64))
            np.testing.assert_array_equal(dark, possible & ((pixels @ planes.T + bias).max(axis=-1) <= 0))
            self.assertEqual(budget.available_value_visits - budget.remaining_visits, 16 * 2 * 3 * (32 + 5))
            budget.remaining_visits = 16 * 2 * 3 * (32 + 5) - 1
            attempted = []
            self.assertIsNone(evaluate_guarded_stock_color(pixels, prepared, stripes, work_budget=budget,
                temporary=4096, attempted_numerical_columns=attempted))
            self.assertEqual(attempted, [32, 64])

    def test_guarded_color_filter_preserves_dense_membership_and_original_guards(self):
        pixels = self._pixels()
        bounds = np.vstack((self._STOCK_BOUNDS, (.25, .25, .25, -782.25)))
        pixels[62, 64] = 1400
        pixels[64, 64] = 1300
        traces = (30, 47, 64, 81, 90)
        plan = _NativeRead(50, 78, (50,) * pixels.shape[1], (78,) * pixels.shape[1])
        expected = observe_material_raster_divider(pixels, plan, bounds, traces,
            short_kernel=2, long_kernel=4, work_budget=self._budget())
        guards = tuple((trace, 56, 60) for trace in traces)
        actual = observe_guarded_raster_divider(pixels, plan, bounds, traces, guards,
            short_kernel=2, long_kernel=4, work_budget=self._budget())
        self.assertIsNotNone(expected)
        self.assertIsNotNone(actual)
        np.testing.assert_array_equal(actual.mask, expected.mask)
        np.testing.assert_array_equal(actual.material, expected.material)
        possible = _unpack(actual.guarded_color_read.possible_mask_hex, actual.material.shape)
        self.assertTrue(possible[62 - plan.first, 64])
        self.assertFalse(actual.material[62 - plan.first, 64])
        self.assertIn(64, actual.guarded_color_read.numerical_boundary_columns)
        self.assertIsNone(observe_guarded_raster_divider(pixels, plan, bounds, traces, ((64, 62, 63),),
            short_kernel=2, long_kernel=4, work_budget=self._budget()))

    def test_indexed_stock_keeps_exact_facets_and_rechecks_numerical_boundary(self):
        from x5crop.detection.photo_geometry.native_stock_color_index import stock_blue_limits

        pixels = self._pixels()
        bounds = np.vstack((self._STOCK_BOUNDS, (.25, .25, .25, -782.25)))
        pixels[62, 64], pixels[64, 64] = 1400, 1300
        traces = (30, 47, 64, 81, 90)
        guards = tuple((trace, 56, 60) for trace in traces)
        plan = _NativeRead(50, 78, (50,) * pixels.shape[1], (78,) * pixels.shape[1])
        limits = stock_blue_limits(bounds, (2, 6, 2, 6))
        def read(index):
            return observe_guarded_raster_divider(pixels, plan, bounds, traces, guards,
                short_kernel=2, long_kernel=4, work_budget=self._budget(), stock_limits=index)

        original, indexed = read(None), read(limits)
        self.assertEqual(original.guarded_color_read, indexed.guarded_color_read)
        certified = _unpack(indexed.certified_interior_hex, indexed.material.shape)
        self.assertTrue(certified.any())
        self.assertFalse(certified[64 - plan.first, 64])
        self.assertIn(64, indexed.guarded_color_read.numerical_boundary_columns)
        np.testing.assert_array_equal(original.mask, indexed.mask)

    def test_stock_interval_is_only_a_positive_certificate_inside_the_full_hull(self):
        from x5crop.detection.photo_geometry.native_film_material import _distance
        from x5crop.detection.photo_geometry.native_stock_color_index import stock_blue_limits, stock_interior

        normals = np.vstack((np.eye(3), -np.eye(3), (.7, -.5, .3), (-.4, .2, -.8)))
        planes = np.column_stack((normals, (-65535, -65535, -65535, 0, 0, 0, -15000, 1000)))
        limits = stock_blue_limits(planes, (0, 256, 0, 256))
        lower, upper = limits
        valid = np.flatnonzero(lower <= upper)
        self.assertGreater(len(valid), 1000)
        for red in (0, 255):
            for green in (0, 255):
                for blue in limits:
                    corners = np.column_stack(((valid >> 8)*256+red, (valid & 255)*256+green,
                                               blue[valid])).astype(np.uint16)
                    self.assertTrue(stock_interior(corners, limits).all())
                    self.assertTrue((_distance(corners, planes) == 0).all())
        restricted = stock_blue_limits(planes, (0, 1, 0, 1))
        self.assertFalse(stock_interior(np.full((2, 3), 65535, np.uint16), restricted).any())

    def test_two_complete_signed_faces_are_needed_to_contradict_an_original_role(self):
        traces = (5, 12, 19)
        guard = SimpleNamespace(left_ids=('a', 'aa'), right_ids=('b', 'bb'), read_interval=(40, 65))
        divider = SimpleNamespace(plan=guard)
        plans = tuple(GuardedMaterialFacePlan(1, dark, key, key*2) for key, dark in (('a', True), ('b', False)))

        def faces(*, missing=False, reuse=False):
            pair = tuple(SimpleNamespace(material_group_id='one-wall', original_edge_id=p.original_edge_id,
                material_edge_id=p.broad_edge_id, increasing_side_dark=p.increasing_side_dark,
                samples=tuple(SimpleNamespace(trace=t, source_transition_ids=(('a' if reuse else p.original_edge_id, t),))
                    for t in (traces[:-1] if missing and p.increasing_side_dark else traces))) for p in plans)
            return GuardedMaterialFaceRead(plans, (None, None), (GuardedDividerFaceAttempt(1, True, pair),))

        forward = confirmed_raster_faces(faces(), (divider,), 1, traces)
        backward = confirmed_raster_faces(faces(), (divider,), -1, traces)
        self.assertEqual(forward[1], ('a', FiniteInterval(39.5, 64.5), frozenset(traces)))
        self.assertEqual(forward[1], backward[2])
        self.assertEqual(forward[2], backward[1])
        self.assertFalse(confirmed_raster_faces(faces(missing=True), (divider,), 1, traces))
        self.assertFalse(confirmed_raster_faces(faces(reuse=True), (divider,), 1, traces))
        guard.right_ids = ('b',)
        self.assertFalse(confirmed_raster_faces(faces(), (divider,), 1, traces))

    def test_rim_requires_attachment_on_the_original_column_not_just_nearby_stock(self):
        from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
        from x5crop.detection.photo_geometry.native_guarded_raster_height import _connected_rim_contact
        from x5crop.detection.photo_geometry.native_rim_types import NativeRimRead

        plan = SimpleNamespace(kernels=(5, 10, 2), source_normal_length=100, cell_stride=10,
                               rails=(SimpleNamespace(outward_rgb_minimum=(65000,)*3),)*2)
        rail = (plan, 100, 0, np.full(3, 40), np.full(3, 40))
        references = ((2, self._STOCK_BOUNDS), (3, self._STOCK_BOUNDS))
        pixels = np.full((100, 7, 3), 65000, dtype=np.uint16)
        pixels[40:48] = 1000
        pixels[48:] = 24000

        def measure():
            read = NativeRimRead(_rgb_bytes(pixels[:, 3]), _rgb_bytes(pixels[31:55]), None)
            return _connected_rim_contact(15, False, read, rail, references, self._STOCK_BOUNDS, self._budget())

        link = measure()
        self.assertIsNotNone(link)
        self.assertEqual(link.anchor_depths, (40,))
        self.assertIn((48, 15), link.attached_cuts)
        self.assertTrue(link.contact.position_px.contains(47.5))
        pixels[40:48, 3] = 24000
        self.assertIsNone(measure())

    def test_rim_uses_registered_material_ids_even_when_other_cores_failed(self):
        from x5crop.detection.photo_geometry.native_guarded_raster_height import _delineated_photos

        def face(ordinal, group):
            return SimpleNamespace(divider_ordinal=ordinal), SimpleNamespace(material_group_id=group)

        links = (face(2, 'stock:1'), face(3, 'stock:2'))
        pairs = (SimpleNamespace(evidence_group_ids=('stock:2', 'stock:1')),)
        self.assertEqual(_delineated_photos(SimpleNamespace(connected_faces=links), pairs, 4), {3})
        for altered in (links[:1], (*links, face(1, 'stock:1')), (*links, face(2, 'stock:3'))):
            with self.assertRaises(ValueError):
                _delineated_photos(SimpleNamespace(connected_faces=altered), pairs, 4)

    def test_guarded_partition_keeps_a_stock_crossing_cell_unassigned(self):
        source_shape = (25, 30)
        traces = (4, 14, 24)
        barrier = ((11, np.ones((2, 30), dtype=bool)),)
        content = tuple((Box(trace, normal, trace + 2, normal + 2), region)
                        for normal in (4, 18) for region, trace in enumerate(traces))
        cells = (*content, (Box(13, 10, 15, 13), 1))
        proof = observe_material_partition(source_shape, barrier, traces, cells,
            trace_guard_px=1, expected_photo_count=2, work_budget=self._budget())
        self.assertEqual(tuple(part.witness_indices for part in proof.compartments), ((0, 1, 2), (3, 4, 5)))
        self.assertEqual(tuple((row.witness_index, row.intersected_ordinals) for row in proof.unassigned), ((6, (1,)),))
        self.assertEqual(observe_material_compartments(source_shape, barrier, traces, cells,
            trace_guard_px=1, expected_photo_count=2, work_budget=self._budget()), ())

    def test_guarded_palette_checks_both_ends_before_charging_either_mask(self):
        plans = (TerminalReadPlan(False, (0, 32), 3), TerminalReadPlan(True, (96, 128), 3))
        pixels = np.full((128, 32, 3), 65000, dtype=np.uint16)
        pixels[-1, 15, 0] = 63000
        paid, unsplit = self._budget(), self._budget()
        palettes = guarded_terminal_palettes(pixels, plans, paid)
        self.assertEqual(palettes[1][0], (63000, 65000, 65000))
        for plan, palette in zip(plans, palettes, strict=True):
            self.assertTrue(reserve_guarded_terminal_front(paid, plan, 32, 3, 64, palette_prepaid=True))
            self.assertTrue(reserve_guarded_terminal_front(unsplit, plan, 32, 3, 64))
            saved = capture_source_exterior_rgb(pixels, plan, allow_measured_variation=True, palette=palette)
            direct = capture_source_exterior_rgb(pixels, plan, allow_measured_variation=True)
            np.testing.assert_array_equal(saved[2], direct[2])
        self.assertEqual(paid.remaining_visits, unsplit.remaining_visits)
        pixels[100, -1, 2] = 61000
        rejected = self._budget()
        self.assertIsNone(guarded_terminal_palettes(pixels, plans, rejected))
        self.assertEqual(rejected.steps, paid.steps[:1])
        self.assertLess(rejected.steps[0].value_visit_bound, unsplit.steps[0].value_visit_bound)
        empty = self._budget()
        empty.remaining_visits = 0
        self.assertIsNone(guarded_terminal_palettes(SimpleNamespace(shape=pixels.shape), plans, empty))
        self.assertFalse(empty.steps)

    def test_exterior_association_requires_the_contact_connected_to_the_actual_plate(self):
        pixels = np.full((128, 32, 3), 19000, dtype=np.uint16)
        pixels[:, :3] = pixels[:, -3:] = pixels[96:] = 65531
        pixels[81:96, 3:-3] = 65525
        pixels[53:60, 3:-3] = 65525
        traces = (7, 15, 24)
        query = SimpleNamespace(query_id="query:source", trace_positions_px=traces,
            boundary_axis_scale_px_per_mm=PositiveInterval(40., 40.))
        plan = TerminalReadPlan(True, (36, 128), 3)
        capture = capture_source_exterior_rgb(pixels, plan)
        front = _bind_terminal_front("source:test", query, plan, capture, (), (), allow_measured_contact=True)
        self.assertIsInstance(front, GuardedMeasuredTerminalFront)
        self.assertEqual(front.contacts, tuple((trace, 96) for trace in traces))

        raw = {}
        edges = []
        for name, interval in (("exterior", FiniteInterval(78., 83.)), ("reflection", FiniteInterval(50., 61.))):
            keys = tuple(ObservationId(f"{name}:{trace}") for trace in traces)
            raw.update((key, SimpleNamespace(trace_coordinate_px=trace, polarity=1, query_id=query.query_id,
                physical_position_interval_px=interval)) for key, trace in zip(keys, traces, strict=True))
            edges.append(SimpleNamespace(observation_id=ObservationId(f"edge:{name}"),
                polarity=1, measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE, transition_ids=keys))
        plans = guarded_exterior_edge_plans(front, query, edges, raw)
        self.assertEqual(len(plans), 2)
        result = observe_guarded_exterior_read(pixels, front, query, edges, raw, capture[2], self._budget())
        self.assertEqual(result.associated_edges, (ObservationId("edge:exterior"),))
        self.assertEqual(result.positions, (81,) * len(traces))
        with self.assertRaisesRegex(ValueError, "recorded source rays"):
            guarded_exterior_read(front, query, plans, "0000" * (len(result.rgb_hex) // 4), capture[2])

    def test_face_extension_measures_only_stock_connected_to_the_original_divider(self):
        pixels = self._pixels()
        pixels[40:45, 26:102] = 1000
        pixels[48:50, 26:102] = 1000
        divider = self._measure(pixels)
        self.assertIsNotNone(divider)
        edges = tuple(SimpleNamespace(
            effective_full_position_interval_px=FiniteInterval.exact(position),
            full_direction_interval_degrees=FiniteInterval.exact(0.0),
            reference_trace_px=64.0,
            physical_line_region=None,
        ) for position in (40.0, 84.0))

        core = extend_measured_material_at_traces(
            pixels, divider, edges, self._STOCK_BOUNDS, (30, 64, 90),
            radius=2, work_budget=self._budget(),
        )
        self.assertIsNotNone(core)
        self.assertTrue(core.mask[48 - core.first_row, 64])
        self.assertFalse(core.mask[43 - core.first_row, 64])
        self.assertFalse(core.mask[48 - core.first_row, 55])

    def test_width_face_plan_requires_two_dividers_and_unique_direct_parents(self):
        def edge(key, basis, role):
            return SimpleNamespace(observation_id=ObservationId(key), measurement_basis=basis,
                qualified_anchor_roles=(role,), trace_coordinates_px=(30, 64, 90),
                physical_line_region=object(), full_direction_interval_degrees=FiniteInterval.exact(0))

        direct = BoundaryEdgeMeasurementBasis.DIRECT_TRACE
        aggregate = BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE
        first = edge("edge:1", direct, BoundaryRole.END)
        last = edge("edge:2", direct, BoundaryRole.START)
        first_peer = edge("edge:3", aggregate, BoundaryRole.END)
        last_peer = edge("edge:4", aggregate, BoundaryRole.START)
        edges = {item.observation_id: item for item in (first, last, first_peer, last_peer)}
        first_inside = ObservationId("edge:first-inner")
        last_inside = ObservationId("edge:last-inner")
        groups = (SimpleNamespace(original_plans=(
            NativeRasterPlanAttempt((first.observation_id, first_inside), (10, 12)),
            NativeRasterPlanAttempt((first_peer.observation_id, first_inside), (10, 12)),
        )), SimpleNamespace(original_plans=(
            NativeRasterPlanAttempt((last_inside, last_peer.observation_id), (30, 32)),
        )))
        first_link, last_link = (SimpleNamespace(support_observation_id=peer.observation_id,
            final_edge_observation_id=parent.observation_id, compatible_existing_edge_ids=(parent.observation_id,))
            for parent, peer in ((first, first_peer), (last, last_peer)))
        self.assertEqual(_registered_width_face_plans(groups, edges, (first_link, last_link), (),
            work_budget=self._budget()), ((0, True, first, first_peer), (1, False, last, last_peer)))
        self.assertEqual(_registered_width_face_plans(groups[:1], edges, (first_link, last_link), (),
            work_budget=self._budget()), ())
        last_link.compatible_existing_edge_ids = (last.observation_id, first.observation_id)
        self.assertEqual(_registered_width_face_plans(groups, edges, (first_link, last_link), (),
            work_budget=self._budget()), ())

    def test_guarded_width_groups_only_contained_original_edges(self):
        traces = (20, 32, 44, 56, 68, 80)
        full = SimpleNamespace(observation_id=ObservationId('edge:full'),
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE, polarity=1,
            qualified_anchor_roles=(BoundaryRole.START,), trace_coordinates_px=traces,
            transition_ids=tuple(ObservationId(f'raw:{trace}') for trace in traces),
            effective_full_position_interval_px=FiniteInterval(45, 55),
            physical_line_region=object(), full_direction_interval_degrees=FiniteInterval.exact(0),
            raw_evidence_group_id=ObservationId('raw-group:1'))
        alias = SimpleNamespace(**vars(full))
        alias.observation_id = ObservationId('edge:contained')
        alias.transition_ids = full.transition_ids[1:]
        alias.trace_coordinates_px = traces[1:]
        peer = SimpleNamespace(**vars(full))
        peer.observation_id = ObservationId('edge:peer')
        peer.measurement_basis = BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
        edges = {edge.observation_id: edge for edge in (full, alias, peer)}
        registrations = {peer.observation_id: SimpleNamespace(final_edge_observation_id=None,
            compatible_existing_edge_ids=(alias.observation_id, full.observation_id),
            kind=AggregateEdgeResolutionKind.AMBIGUOUS_EXISTING_MATCH)}
        self.assertEqual(_registered_face(tuple(edges), BoundaryRole.START, 1, edges, registrations, traces),
                         (full, peer))
        alias.transition_ids = (ObservationId('raw:other'), *alias.transition_ids[1:])
        self.assertIsNone(_registered_face(tuple(edges), BoundaryRole.START, 1, edges, registrations, traces))

    def test_guarded_width_cannot_spend_the_existing_ordinal_scan_reserve(self):
        budget = NativeCompartmentBudget('source:test', 'lane:test', available_value_visits=100,
            persistent_input_bytes=0, maximum_temporary_bytes=100)
        width = GuardedDividerEvidenceWork(budget, 40, 60)
        stage = NativeCompartmentStage.MATERIAL_FACE_PLAN
        self.assertFalse(width.reserve(stage, 61, 10))
        self.assertFalse(width.reserve(stage, 10, 41))
        self.assertTrue(width.reserve(stage, 60, 40, retain=40))
        self.assertTrue(budget.reserve(NativeCompartmentStage.SOURCE_MEMBERSHIP, 40, 60))

    def test_guarded_interior_scene_refutation_checks_every_region(self):
        direction = FiniteInterval.exact(0.0)
        edge = SimpleNamespace(observation_id=ObservationId('edge:1'), full_direction_interval_degrees=direction,
            effective_full_position_interval_px=FiniteInterval(10, 12), position_protection_interval_px=None,
            reference_trace_px=0.0, physical_line_region=None)
        line = SimpleNamespace(fit_direction_interval_degrees=direction, reference_trace_px=0.0,
            physical_line_region=None, sequence_connection_constraint=None)
        bindings = (SimpleNamespace(observation_id=edge.observation_id, line_evidence=line,
                                    full_position_interval_px=FiniteInterval(11, 13)),)
        roles = NativeOrdinalRoleEvidence(1, (), (), (), ())
        witnesses = ((Box(0, 15, 2, 17), ObservationId('cell:1')),
                     (Box(3, 16, 5, 19), ObservationId('cell:2')),
                     (Box(6, 17, 8, 20), ObservationId('cell:3')))
        self.assertIsNotNone(roles.scene_role_conflict(1, edge, bindings, witnesses, True, require_all=True))
        overlap = (Box(3, 11, 5, 13), ObservationId('cell:2'))
        self.assertIsNone(roles.scene_role_conflict(1, edge, bindings,
            (witnesses[0], overlap, witnesses[2]), True, require_all=True))

    def test_connected_exterior_uses_only_unchanged_terminal_roles(self):
        stock, aperture, scanner = (ObservationId(value) for value in ('stock:1', 'edge:inner', 'edge:outer'))
        protection = TerminalStockProtection('source:test', 'lane:test', 'query:test', BoundaryAxis.X, 1,
            BoundaryRole.END, stock, aperture, scanner, FiniteInterval(97, 102))
        exterior = ConnectedOpticalTerminalRead(('', ''), (0, 101), (
            ConnectedTerminalExteriorFace(stock, scanner, 100.5, ()),))
        literal = SimpleNamespace(observation_id=scanner,
                                  line_evidence=SimpleNamespace(physical_position_offset_px=FiniteInterval.exact(0)))
        variant = SimpleNamespace(role_bindings=(None, literal))
        result, _ = apply_connected_exterior_terminals((protection,), exterior, (variant,), work_limit=256)
        self.assertEqual(result[0].terminal_exterior_px, 100.5)
        self.assertIsNone(result[0].full_width_stock_limit_px)
        self.assertEqual(result[0].output_normal_px, protection.required_source_normal_px)
        shifted = SimpleNamespace(observation_id=scanner,
                                  line_evidence=SimpleNamespace(physical_position_offset_px=FiniteInterval.exact(2)))
        result, _ = apply_connected_exterior_terminals((protection,), exterior,
            (variant, SimpleNamespace(role_bindings=(None, shifted))), work_limit=256)
        self.assertEqual(result, (protection,))

    def test_report_replay_rejects_an_altered_material_mask_with_the_same_outer_bounds(self):
        divider = self._measure(self._pixels())
        self.assertIsNotNone(divider)
        width = divider.material.shape[1]
        traces = (30, 47, 64, 81, 90)
        plan = _NativeRead(50, 78, (50,) * width, (78,) * width)
        terminals = tuple(SimpleNamespace(exterior=SimpleNamespace(
            side_increasing=side, rgb_minimum=(65000,) * 3, rgb_maximum=(65000,) * 3,
        )) for side in (False, True))
        self.assertTrue(all(join.matches_exterior(terminal.exterior)
                            for join, terminal in zip(divider.joins, terminals, strict=True)))
        self.assertFalse(divider.joins[0].matches_exterior(terminals[1].exterior))
        mask = _pack(divider.material)
        proof = NativeRasterDividerCertificate(
            ObservationId("divider:test"), (ObservationId("edge:test"),), (50, 78),
            divider.joins, mask, sha256(bytes.fromhex(mask)).hexdigest(),
        )
        first, replayed = _replay_raster_mask(proof, plan, traces, terminals, short_kernel=2, long_kernel=4)
        self.assertEqual(first, divider.first)
        np.testing.assert_array_equal(replayed, divider.mask)
        modified = divider.material.copy()
        modified[7, 57] = False
        with self.assertRaisesRegex(ValueError, "mask"):
            _replay_raster_mask(replace(proof, material_mask_hex=_pack(modified)), plan, traces, terminals,
                                short_kernel=2, long_kernel=4)

    def test_guarded_face_restores_only_the_signed_original_alias_in_its_own_divider(self):
        original_id = ObservationId("edge:direct")
        broad_id = ObservationId("edge:broad")
        region = object()
        original = SimpleNamespace(measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
            qualified_anchor_roles=(BoundaryRole.START, BoundaryRole.END), polarity=1,
            physical_line_region=region, full_direction_interval_degrees=FiniteInterval.exact(0))
        broad = SimpleNamespace(**vars(original))
        broad.measurement_basis = BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
        edges = {original_id: original, broad_id: broad}
        resolution = SimpleNamespace(support_observation_id=broad_id, final_edge_observation_id=original_id,
                                    compatible_existing_edge_ids=(original_id,))
        face = SimpleNamespace(plan=SimpleNamespace(left_ids=(), right_ids=(original_id, broad_id)))
        plans = guarded_material_face_plans((face,), edges, (resolution,), direction=1, budget=self._budget())
        self.assertEqual(len(plans), 1)
        read = GuardedMaterialFaceRead(plans, (None, None), (GuardedDividerFaceAttempt(1, True, (object(),)),))
        self.assertEqual(read.roles(2, 1), {(2, original_id)})
        self.assertEqual(read.roles(2, -1), {(1, original_id)})
        missing = replace(read, divider_attempts=(GuardedDividerFaceAttempt(1, True, (None,)),))
        self.assertEqual(missing.roles(2, 1), set())
        ambiguous = replace(read, plans=(*plans, replace(plans[0], divider_ordinal=2)))
        self.assertEqual(ambiguous.roles(3, 1), set())

        original.qualified_anchor_roles = (BoundaryRole.END,)
        broad.qualified_anchor_roles = (BoundaryRole.END,)
        broad.measurement_basis = BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE
        self.assertEqual(guarded_material_face_plans((face,), edges, (resolution,), direction=1, budget=self._budget()), ())
        measured_plans = guarded_material_face_plans((face,), edges, (resolution,), direction=1,
            budget=self._budget(), allow_cross_material=True)
        self.assertEqual(measured_plans, plans)
        observed = SimpleNamespace(material_group_id=ObservationId("material:test"))
        read = GuardedMaterialFaceRead(measured_plans, (None, None), (GuardedDividerFaceAttempt(1, True, (observed,)),))
        self.assertEqual(set(read.role_face_ids(2, 1)), {(2, original_id)})
        self.assertEqual(set(read.role_face_ids(2, -1)), {(1, original_id)})
        observed.samples = (SimpleNamespace(trace=5), SimpleNamespace(trace=10))
        self.assertEqual(set(read.role_face_ids(2, 1, complete_traces=(5, 10))), {(2, original_id)})
        self.assertEqual(read.role_face_ids(2, 1, complete_traces=(5, 10, 15)), {})
        self.assertEqual(guarded_material_face_plans((face,), edges, (resolution,), direction=1, budget=
            NativeCompartmentBudget("source:test", "lane:test", available_value_visits=0,
                                    persistent_input_bytes=0, maximum_temporary_bytes=0)), ())
        resolution.compatible_existing_edge_ids = (original_id, broad_id)
        self.assertEqual(guarded_material_face_plans((face,), edges, (resolution,), direction=1,
                                                     budget=self._budget()), ())
        resolution.compatible_existing_edge_ids = (original_id,)
        broad.polarity = -1
        self.assertEqual(guarded_material_face_plans((face,), edges, (resolution,), direction=1,
                                                     budget=self._budget()), ())

    def test_guarded_scene_refutation_requires_actual_overlying_rays_in_all_regions(self):
        edge = ObservationId("edge:literal")
        traces = (10, 40, 70)
        originals = {trace: ((ObservationId(f"raw:{trace}"),), FiniteInterval(20, 25)) for trace in traces}
        readings = tuple(GuardedSceneRay(1, trace, ObservationId(f"scene:{region}"),
                                         Box(trace, 42, trace + 3, 60), region, "", True)
                         for region, trace in enumerate(traces))
        fact = refute_same_trace_scene_role(1, edge, 1, readings, originals, 4)
        self.assertEqual(tuple(item.scene.trace for item in fact.conflicts), traces)
        self.assertIsNone(refute_same_trace_scene_role(0, edge, 1, readings, originals, 4))
        only_two = (*readings[:2], replace(readings[-1], separate_from_stock=False))
        self.assertIsNone(refute_same_trace_scene_role(1, edge, 1, only_two, originals, 4))
        moved = {**originals, traces[-1] - 1: originals[traces[-1]]}
        del moved[traces[-1]]
        self.assertIsNone(refute_same_trace_scene_role(1, edge, 1, readings, moved, 4))

        part = tuple((trace, FiniteInterval(42, 100)) for trace in traces)
        self.assertEqual(refuted_same_trace_compartment_sites(part, originals, 4),
                         (traces[0], FiniteInterval(20, 25), FiniteInterval(38, 104)))
        self.assertIsNone(refuted_same_trace_compartment_sites(part, moved, 4))

    def test_guarded_scene_ray_does_not_treat_scanner_background_as_photo(self):
        stock_planes = (np.array([[1.0, 0.0, 0.0, -1000.0]]),) * 3
        floor = np.array([62000, 62000, 62000])
        photo = np.full((18, 3), 12000, dtype=np.uint16)
        scanner = np.full((18, 3), 64000, dtype=np.uint16)
        self.assertTrue(_read_scene_ray(photo, stock_planes, floor, 4, 9))
        self.assertFalse(_read_scene_ray(scanner, stock_planes, floor, 4, 9))
        photo[9] = scanner[9]
        self.assertFalse(_read_scene_ray(photo, stock_planes, floor, 4, 9))
