"""Exercise original native windows and the independent contact witnesses."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import Box, EvidenceState, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.native_aperture_terminals import NativeTerminalSceneWitness
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_film_material import NativeFilmMaterialReference
from x5crop.detection.photo_geometry.native_material_direct_rails import (
    guarded_color_filter_cost, guarded_color_filter_facets,
)
from x5crop.detection.photo_geometry.native_contact_material import (
    NativeContactDenseTextureObservation,
    NativeContactDenseTexturePlan,
    NativeContactTextureObservation,
    _dense_texture_windows,
    _observe_dense_texture,
    _registered_dense_plan,
    _validate_dense_texture_read,
    _validate_texture_read,
)
from x5crop.detection.photo_geometry.native_contact_source_faces import (
    observe_source_contact_face, source_contact_scenes, verify_source_contact_face,
)
from x5crop.detection.photo_geometry.native_contact_spectral_faces import (
    measure_spectral_contact_faces, spectral_contact_candidates, verify_spectral_contact_faces,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import (
    NativePhotoMaterialTextureWindow,
    _pack,
)
from x5crop.detection.photo_geometry.native_terminal_stock_faces import (
    _exterior_trace_ranges,
    _full_width_stock_limit,
    _read_terminal_stock_contact,
    _scanner_guard,
    choose_terminal_stock_donor,
    clipped_terminal_exterior_confirmed,
    clipped_terminal_exterior_palette,
    clipped_terminal_stock_scene_contacts,
    terminal_exterior_traces_confirmed,
    terminal_stock_suffix_reaches_outer_face,
)
from x5crop.detection.photo_geometry.native_terminal_exterior_prefix import terminal_exterior_extent
from x5crop.detection.photo_geometry.native_terminal_stock_protection import (
    TerminalFaceConflict, TerminalStockProtection, terminal_stock_role_conflicts,
)
from x5crop.detection.photo_geometry.robust_line_fit import physical_line_region
from x5crop.detection.photo_geometry.template_cross_model import CrossLineProjectionBasis


class NativeContactMaterialTest(unittest.TestCase):
    def setUp(self):
        stride = 15
        feature = np.zeros((45, 3 * stride - 4), dtype=bool)
        feature[:, stride] = True
        window_a = NativePhotoMaterialTextureWindow(ObservationId("raw:a"), 50, 65, 100, 145, stride)
        window_b = NativePhotoMaterialTextureWindow(ObservationId("raw:b"), 150, 165, 100, 145, stride)
        self.first = NativeContactTextureObservation(
            window_a.raw_id, "original-query", 0, window_a, 1, 2.0, _pack(feature),
            ((255.0, 0.5),) * 3,
        )
        self.second = NativeContactTextureObservation(
            window_b.raw_id, "original-query", 2, window_b, -1, 2.0, _pack(feature), (),
        )
        self.plan = (("original-query", ((0, window_a),)), ("original-query", ((2, window_b),)))
        self.feature = feature

    def test_complete_crossings_must_retain_independent_original_queries(self):
        _validate_texture_read((self.first, self.second), self.plan)
        with self.assertRaisesRegex(ValueError, "original full raw window"):
            _validate_texture_read((replace(self.first, query_id="new-query"), self.second), self.plan)
        with self.assertRaisesRegex(ValueError, "independent native texture regions"):
            _validate_texture_read((self.first, replace(self.second, region=self.first.region)), self.plan)
        with self.assertRaisesRegex(ValueError, "independent native texture regions"):
            _validate_texture_read((replace(self.first, cell_signals=()), self.second), self.plan)

    def test_disconnected_crossing_keeps_the_contact_eligible(self):
        self.feature[22, :] = False
        broken = replace(self.second, connected_feature_hex=_pack(self.feature))
        with self.assertRaisesRegex(ValueError, "measured same-sign crossing"):
            _validate_texture_read((self.first, broken), self.plan)


class DenseContactMaterialTest(unittest.TestCase):
    def setUp(self):
        self.traces = tuple(range(30, 231, 20))
        identity = ObservationId("registered-line")
        physical = physical_line_region(((30, FiniteInterval(99, 101)), (230, FiniteInterval(99, 101))),
                                        .05, 130)
        self.edge = SimpleNamespace(physical_line_region=physical)
        self.plan = NativeContactDenseTexturePlan(identity, "original-query", (30, 231), (75, 125),
                                                 8, 6, len(physical.vertices))

    def test_dense_observations_replay_in_original_regions(self):
        expected = {}
        for region, window in _dense_texture_windows(self.plan, self.edge, self.traces):
            expected.setdefault(region, window)
        observations = []
        for region in (0, 2):
            window = expected[region]
            height = window.normal_stop - window.normal_start
            feature = np.zeros((height, 3 * self.plan.trace_step - 4), dtype=bool)
            feature[:, self.plan.trace_step] = True
            observations.append(NativeContactDenseTextureObservation(region, window, 1, 2.0,
                _pack(feature), ((7.0, .3),) * (height // window.normal_step)))
        first, second = observations
        _validate_dense_texture_read((first, second), self.plan, self.edge, self.traces)
        wrong = replace(second.window, normal_start=second.window.normal_start + 1,
                        normal_stop=second.window.normal_stop + 1)
        with self.assertRaisesRegex(ValueError, "complete registered line"):
            _validate_dense_texture_read((first, replace(second, window=wrong)),
                                         self.plan, self.edge, self.traces)

    def test_dense_plan_reserves_full_line_then_accounts_for_every_legal_alignment(self):
        planned = _registered_dense_plan(self.plan, self.edge, self.traces)
        spans = tuple(w.normal_stop - w.normal_start
                      for _, w in _dense_texture_windows(self.plan, self.edge, self.traces))
        self.assertTrue(spans)
        self.assertEqual(planned.registered_normal_span, sum(spans))
        maximum = self.plan.window_count_bound * (self.plan.normal_interval[1] - self.plan.normal_interval[0])
        self.assertLess(planned.value_visits, self.plan.value_visits)
        self.assertEqual(self.plan.value_visits - planned.value_visits,
                         128 * 4 * self.plan.trace_step * (maximum - sum(spans)))
        self.assertEqual(self.plan.temporary_bytes, planned.temporary_bytes)
        for bad in (-1, True, maximum + 1):
            with self.assertRaises(ValueError):
                _ = replace(planned, registered_normal_span=bad).value_visits

    def test_actual_separator_breaks_dense_texture_even_with_photo_content(self):
        pixels = np.full((170, 260, 3), 2000, dtype=np.uint16)
        random = np.random.default_rng(42)
        pixels[:, 23:238] = random.integers(15000, 63000, (170, 215, 3), dtype=np.uint16)
        pixels[94:107] = 2000
        self.assertEqual(_observe_dense_texture(pixels, self.plan, self.edge, self.traces), ())


class TerminalStockExteriorTest(unittest.TestCase):
    def test_remeasured_face_only_refutes_the_same_conflicting_terminal_binding(self):
        traces = (0, 20)
        original, measured = (physical_line_region(tuple((y, FiniteInterval(x, x + 1)) for y in traces),
                                                   .05, 10) for x in (60, 66))
        old_id = ObservationId("original-face")
        replacement = TerminalFaceConflict(old_id, original, measured)
        terminal = TerminalStockProtection("source", "lane", "query", BoundaryAxis.X, 1, BoundaryRole.END,
            ObservationId("stock"), ObservationId("photo-face"), ObservationId("scanner-face"),
            FiniteInterval(70, 81), incompatible_inner=replacement)
        template = SimpleNamespace(count=2, direction=1)
        bound = SimpleNamespace(observation_id=old_id, line_evidence=SimpleNamespace(
            physical_line_region=original, physical_position_offset_px=FiniteInterval.exact(0)))
        wrong = SimpleNamespace(template=template, role_bindings=(None, None, None, bound))
        reversed_roles = SimpleNamespace(template=template, role_bindings=(None, bound, None, None))
        ambiguous = SimpleNamespace(template=template, role_bindings=(None, None, None, None))
        self.assertTrue(terminal.rejects_incompatible_inner(wrong))
        self.assertFalse(terminal.rejects_incompatible_inner(reversed_roles))
        conflicts, _ = terminal_stock_role_conflicts((terminal,), (wrong, wrong), work_limit=20)
        self.assertEqual(tuple((item.role_index, item.observation_id) for item in conflicts), ((3, old_id),))
        self.assertFalse(terminal_stock_role_conflicts((terminal,), (wrong, ambiguous), work_limit=20)[0])
        self.assertFalse(terminal_stock_role_conflicts((terminal,), (wrong,), work_limit=4)[0])
        with self.assertRaisesRegex(ValueError, "disjoint"):
            TerminalFaceConflict(old_id, original, original)

    def test_expensive_stock_candidates_leave_the_balance_for_a_registered_donor(self):
        traces = (2, 5, 8)
        raw, edges = {}, {}
        for name, coordinate in (("left", 10), ("long", 350), ("short", 22)):
            ids = tuple(ObservationId(f"raw:{name}:{trace}") for trace in traces)
            edges[name] = SimpleNamespace(transition_ids=ids)
            raw.update({identity: SimpleNamespace(transition_id=identity, trace_coordinate_px=trace,
                physical_position_interval_px=FiniteInterval(coordinate - .5, coordinate + .5))
                        for identity, trace in zip(ids, traces, strict=True)})
        long, short = (SimpleNamespace(left_edge_observation_id="left", right_edge_observation_id=name,
            transition_ids=edges["left"].transition_ids + edges[name].transition_ids) for name in ("long", "short"))
        query = SimpleNamespace(trace_positions_px=traces)
        work = NativeCompartmentBudget("source", "lane", available_value_visits=1000000,
                                       persistent_input_bytes=0, maximum_temporary_bytes=32 * 1024**2)
        self.assertIs(choose_terminal_stock_donor((long, short), (400, 11), edges, raw, query, work), short)
        self.assertEqual(work.remaining_visits, 1000000)
        self.assertFalse(work.exhausted)

    def test_stock_filter_keeps_exact_dense_mask_with_and_without_replay_allowance(self):
        height, width = 64, 65
        source = np.full((height, width, 3), 2500, dtype=np.uint16)
        source[10:15] = 1010
        source[11, 7, 0] = 1257  # On an original facet after native quantization.
        planes = ((1., 0., 0., -1000.), (-1., 0., 0., 990.), (0., 1., 0., -1000.),
                  (0., -1., 0., 990.), (0., 0., 1., -1000.), (0., 0., -1., 990.)) * 3
        reference = NativeFilmMaterialReference(0, (), planes)
        plan = SimpleNamespace(source_box=Box(0, 0, width, height), exterior_trace_ranges=(), narrow_band=False,
                               increasing=False, recovery=None, inner_face=SimpleNamespace(rays=()))
        exterior = np.zeros(source.shape[:2], dtype=bool)
        expected = _pack(np.broadcast_to((10 <= np.arange(height)[:, None]) & (np.arange(height)[:, None] < 15),
                                         source.shape[:2]))
        dense_visits = (256 + 16 * len(planes)) * height * width
        filter_visits, _ = guarded_color_filter_cost(height, width, len(planes),
            len(guarded_color_filter_facets(np.asarray(planes))))
        for visits, filtered, columns in ((dense_visits, False, ()),
                                          (dense_visits + filter_visits, True, ()),
                                          (3 * dense_visits, True, (0,))):
            with self.subTest(visits=visits):
                work = NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                              persistent_input_bytes=0, maximum_temporary_bytes=16 * 1024**2)
                read = _read_terminal_stock_contact(plan, reference, source, None, exterior, work)
                self.assertEqual(read.material_mask_hex, expected)
                self.assertEqual(read.possible_mask_hex is not None, filtered)
                self.assertEqual(read.numerical_boundary_columns, columns)
                self.assertFalse(work.exhausted)

    def test_sparse_terminal_charges_exact_sites_and_full_boundary_tile_before_use(self):
        from tools.regression.native_terminal_stock_faces_validation import _validate_terminal_colors

        height, width = 64, 65
        source = np.full((height, width, 3), 2500, dtype=np.uint16)
        source[:, 11] = 1000
        source[23, 64] = (1257, 1000, 1000)
        planes = ((1., 0., 0., -1000.), (-1., 0., 0., 990.), (0., 1., 0., -1000.),
                  (0., -1., 0., 990.), (0., 0., 1., -1000.), (0., 0., -1., 990.)) * 3
        reference = NativeFilmMaterialReference(0, (), planes)
        plan = SimpleNamespace(source_id="source", lane_id="lane", source_box=Box(0, 0, width, height),
                               exterior_trace_ranges=(), narrow_band=False, increasing=False, recovery=None,
                               inner_face=SimpleNamespace(rays=()))
        exterior = np.zeros(source.shape[:2], dtype=bool)
        cost, _ = guarded_color_filter_cost(height, width, len(planes),
                                             len(guarded_color_filter_facets(np.asarray(planes))))
        base = height * width * 256 + cost
        sparse = 16 * len(planes) * (height + 1)
        boundary = 16 * len(planes) * height
        required = base + sparse + boundary
        self.assertLess(required, (256 + 16 * len(planes)) * height * width)
        for visits in (base + sparse - 1, required - 1, required):
            with self.subTest(visits=visits):
                work = NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                    persistent_input_bytes=0, maximum_temporary_bytes=16 * 1024**2)
                read = _read_terminal_stock_contact(plan, reference, source, None, exterior, work)
                if visits < required:
                    self.assertIsNone(read)
                    self.assertTrue(work.exhausted)
                    continue
                self.assertEqual(work.remaining_visits, 0)
                self.assertEqual(read.numerical_boundary_columns, (64,))
                self.assertEqual(read.material_mask_hex, _pack(source[..., 0] <= 1257))
                _validate_terminal_colors(source, plan, read)
                for key in ("possible_mask_hex", "material_mask_hex"):
                    with self.assertRaises(ValueError):
                        _validate_terminal_colors(source, plan, replace(read, **{key: _pack(exterior)}))

    def test_only_missing_traces_at_the_transverse_edges_can_belong_to_exterior(self):
        traces = (2, 5, 8, 11, 14)
        self.assertEqual(_exterior_trace_ranges(traces, (5, 8, 11), 16), ((0, 3), (14, 16)))
        self.assertIsNone(_exterior_trace_ranges(traces, (2, 5, 11, 14), 16))

    def test_outer_stock_limit_keeps_original_rays_and_one_transition_at_either_end(self):
        for direction in (-1, 1):
            for role in (BoundaryRole.START, BoundaryRole.END):
                increasing = (role == BoundaryRole.END) == (direction == 1)
                plan = SimpleNamespace(increasing=increasing, short_kernel=4, direction=direction,
                                       role=role, recovery=None)
                hull = FiniteInterval(5., 95.)
                palette = (65535, 65400, 65500)
                read = SimpleNamespace(measured_front=(palette, 50.5))
                attempt = SimpleNamespace(plan=plan, full_exterior=read, original_clipped_exterior_rgb_hex='')
                limit = _full_width_stock_limit(attempt, FiniteInterval.exact(50.5), hull)
                self.assertEqual(limit, 54.5 if increasing else 46.5)
                limit = _full_width_stock_limit(attempt, FiniteInterval(39., 60.), hull)
                item = TerminalStockProtection("source", "lane", "query", BoundaryAxis.Y, direction, role,
                    ObservationId("stock"), ObservationId("inner"), ObservationId("outer"), hull,
                    terminal_exterior_px=50.5, full_width_stock_limit_px=limit)
                self.assertEqual(item.required_source_normal_px, hull)
                self.assertEqual(item.output_normal_px, FiniteInterval(5., 64.) if increasing
                                 else FiniteInterval(35., 95.))
                self.assertEqual(replace(item, full_width_stock_limit_px=None).output_normal_px, hull)
                for invalid in (50.5, 3., 102., float('nan'), 49. if increasing else 51.):
                    with self.assertRaisesRegex(ValueError, "full-width exterior"):
                        replace(item, full_width_stock_limit_px=invalid)
                self.assertIsNone(_full_width_stock_limit(attempt, hull, hull))
                plan.recovery = object()
                self.assertIsNone(_full_width_stock_limit(attempt, FiniteInterval(39., 60.), hull))
                plan.recovery = None
                read.measured_front = ((65535, 61000, 65535), 50.5)
                self.assertIsNone(_full_width_stock_limit(attempt, FiniteInterval(39., 60.), hull))
                read.measured_front = (palette, 50.5)
                attempt.original_clipped_exterior_rgb_hex = "00"
                self.assertIsNone(_full_width_stock_limit(attempt, FiniteInterval(39., 60.), hull))

    def test_exterior_clearance_requires_every_inner_ray_to_be_separate(self):
        for increasing in (True, False):
            sign = 1 if increasing else -1
            ray = SimpleNamespace(position_px=FiniteInterval.exact(50.5-sign*6))
            other = SimpleNamespace(position_px=FiniteInterval.exact(50.5-sign*8))
            plan = SimpleNamespace(increasing=increasing, short_kernel=4,
                                   inner_face=SimpleNamespace(rays=(ray, other)))
            read = SimpleNamespace(measured_front=((65535, 65535, 65535), 50.5))
            attempt = SimpleNamespace(plan=plan, full_exterior=read)
            limit = 50.5+sign*10
            guard = _scanner_guard(attempt, limit)
            self.assertEqual(guard, 4)
            stock = TerminalStockProtection("source", "lane", "query", BoundaryAxis.X, sign, BoundaryRole.END,
                ObservationId("stock"), ObservationId("inner"), ObservationId("outer"), FiniteInterval(20., 80.),
                terminal_exterior_px=50.5, full_width_stock_limit_px=limit, scanner_guard_px=guard)
            self.assertEqual(stock.scanner_limit_px, 50.5+sign*4)
            self.assertEqual(stock.output_normal_px, replace(stock, scanner_guard_px=None).output_normal_px)
            for value in (0, True, 10, 12):
                with self.assertRaisesRegex(ValueError, "scanner clearance"):
                    replace(stock, scanner_guard_px=value)
            with self.assertRaisesRegex(ValueError, "scanner clearance"):
                replace(stock, full_width_stock_limit_px=None)
            self.assertIsNone(_scanner_guard(attempt, None))
            self.assertIsNone(_scanner_guard(attempt, 50.5+sign*4))
            other.position_px = FiniteInterval.exact(50.5-sign*4)
            self.assertIsNone(_scanner_guard(attempt, limit))
            plan.inner_face.rays = ()
            self.assertIsNone(_scanner_guard(attempt, limit))

    def test_verified_scanner_end_does_not_authorize_a_statistical_cross_projection(self):
        stock = TerminalStockProtection("source", "lane", "query", BoundaryAxis.X, 1, BoundaryRole.END,
            ObservationId("stock"), ObservationId("inner"), ObservationId("outer"), FiniteInterval(55., 80.),
            terminal_exterior_px=60.5, full_width_stock_limit_px=70.)
        cross = SimpleNamespace(line_projection_basis=CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION,
                                longitudinal_projection_authority=None)
        self.assertFalse(stock.applies_to_projection(cross))
        cross.longitudinal_projection_authority = SimpleNamespace(state=EvidenceState.UNAVAILABLE)
        self.assertFalse(stock.applies_to_projection(cross))
        cross.longitudinal_projection_authority.state = EvidenceState.SUPPORTED
        self.assertTrue(stock.applies_to_projection(cross))
        cross.line_projection_basis = CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT
        self.assertFalse(stock.applies_to_projection(cross))

    def test_full_width_exterior_stops_at_a_single_changed_pixel_between_rays(self):
        interval = FiniteInterval(38., 52.)
        face = SimpleNamespace(observation_id=ObservationId('outer'), rays=tuple(
            SimpleNamespace(trace_px=t, position_px=FiniteInterval(39., 40.)) for t in (1, 5, 9)))
        plan = SimpleNamespace(increasing=True, source_shape=(96, 11), outer_face=face)
        region = physical_line_region(((1., interval), (9., interval)), 0.05, 5.)
        edge = SimpleNamespace(observation_id=face.observation_id, physical_line_region=region,
            effective_full_position_interval_px=interval, full_direction_interval_degrees=FiniteInterval.exact(0.),
            reference_trace_px=5.)
        original = np.full((96, 11, 3), 65535, dtype=np.uint16)
        original[:40] = 1000
        def locate():
            return terminal_exterior_extent(plan, edge, original, (0, 96), 64)
        self.assertEqual(locate()[1], 39.5)
        original[47, 3, 2] -= 1
        self.assertEqual(locate()[1], 47.5)
        original[68, 4, 1] -= 1
        self.assertIsNone(locate())

    def test_exterior_measurement_must_match_each_original_ray_exactly(self):
        plan = SimpleNamespace(increasing=True, exterior_trace_ranges=((0, 3),))
        color = (60000, 61000, 62000)
        profiles = np.tile(np.array(color, dtype=np.uint16), (3, 2, 1))
        self.assertTrue(terminal_exterior_traces_confirmed(plan, profiles, ((color, color),)))
        self.assertFalse(terminal_exterior_traces_confirmed(plan, profiles, ((color, (60000, 61000, 62001)),)))
        profiles[1, -1, 0] -= 1
        self.assertFalse(terminal_exterior_traces_confirmed(plan, profiles, ((color, color),)))

    def test_clipped_exterior_checks_both_original_faces_and_three_scene_regions(self):
        height, width = 96, 13
        traces = (2, 6, 10)
        scale = 64
        palette = (63000, 64000, 65000)
        source = np.full((height, width, 3), 26000, dtype=np.uint16)
        source[36:73] = 1000
        source[73:80] = 15000
        source[80:] = palette
        for increasing in (False, True):
            with self.subTest(increasing=increasing):
                def original_face(position):
                    physical = position - .5 if increasing else height - position - .5
                    return SimpleNamespace(rays=tuple(
                        SimpleNamespace(trace_px=trace, position_px=FiniteInterval.exact(physical))
                        for trace in traces))

                picture = (10, 17) if increasing else (height - 17, height - 10)
                cells = tuple(NativeTerminalSceneWitness(ObservationId(f"scene:{index}"),
                    Box(trace - 1, picture[0], trace + 1, picture[1]), index) for index, trace in enumerate(traces))
                plan = SimpleNamespace(increasing=increasing, source_shape=(height, width),
                    outer_read_interval=(0, height), source_box=Box(0, 0, width, height), source_exterior=None,
                    exterior_trace_ranges=(), narrow_band=False, short_kernel=4, inner_face=original_face(36),
                    outer_face=original_face(73), scene_cells=cells)
                original = source if increasing else source[::-1]
                profiles = original[:, traces].transpose(1, 0, 2)
                self.assertFalse(terminal_stock_suffix_reaches_outer_face(plan, profiles, scale))
                self.assertEqual(clipped_terminal_exterior_palette(plan, profiles, scale), palette)
                exterior = original[-4:].copy() if increasing else original[:4].copy()
                self.assertTrue(clipped_terminal_exterior_confirmed(plan, exterior, palette))
                exterior[-1, 0, 0] -= 1
                self.assertFalse(clipped_terminal_exterior_confirmed(plan, exterior, palette))

                material = np.all(original == 1000, axis=2)
                exact = np.all(original == palette, axis=2)
                contact = clipped_terminal_stock_scene_contacts(plan, material, exact, profiles, scale, palette)
                self.assertEqual(contact.original_scene_ids, tuple(cell.content_observation_id for cell in cells))
                wrong_outer = SimpleNamespace(**(vars(plan) | {"outer_face": original_face(74)}))
                self.assertIsNone(clipped_terminal_stock_scene_contacts(
                    wrong_outer, material, exact, profiles, scale, palette))
                material[:, 4] = False
                self.assertIsNone(clipped_terminal_stock_scene_contacts(plan, material, exact, profiles, scale, palette))
                inward_read = SimpleNamespace(**(vars(plan) | {"outer_read_interval": (1, height - 1)}))
                self.assertIsNone(clipped_terminal_exterior_palette(inward_read, profiles, scale))


class SourceContactFaceTest(unittest.TestCase):
    def test_missing_opposite_trace_requires_an_actual_connected_rgb_flank(self):
        traces = (2, 7, 12)
        left_rays = tuple(SimpleNamespace(trace_px=x, position_px=FiniteInterval(9.5, 9.5)) for x in traces[:2])
        right_rays = tuple(SimpleNamespace(trace_px=x, position_px=FiniteInterval(19.5, 19.5)) for x in traces)
        shared = SimpleNamespace(polarity=1, rays=right_rays)
        witnesses = tuple(SimpleNamespace(box=Box(x - 1, top, x + 2, top + 2), spatial_region=region,
            content_observation_id=ObservationId(f"content:{top}:{region}"))
            for top in (3, 23) for region, x in enumerate(traces))
        plan = SimpleNamespace(source_box=Box(0, 0, 15, 30), core_interval=(14, 16),
            original_trace_positions=traces, shared_face=shared, left_faces=(SimpleNamespace(rays=left_rays),),
            right_faces=(shared,), stride=3, short_kernel=2, long_kernel=4, scene_cells=witnesses)
        source = np.full((30, 15, 3), 5000, dtype=np.uint16)
        source[10:20] = 1000
        stock, scenes, bodies, _ = source_contact_scenes(plan, source[:, :, 0] == 1000)
        samples = observe_source_contact_face(plan, source, stock, scenes, bodies[0], -1, 9)
        self.assertEqual(tuple(sample.cut_px for sample in samples), (10, 10, 10))
        self.assertTrue(verify_source_contact_face(plan, stock, scenes, bodies[0], -1, 9, samples))
        changed = replace(samples[-1], original_rgb_hex='0' * len(samples[-1].original_rgb_hex))
        self.assertFalse(verify_source_contact_face(plan, stock, scenes, bodies[0], -1, 9, (*samples[:-1], changed)))
        self.assertFalse(verify_source_contact_face(plan, stock, scenes, bodies[1], -1, 9, samples))

    def test_spectral_faces_require_both_scene_flanks_on_the_same_local_stock(self):
        traces = tuple(range(3, 28, 4))
        rays = tuple(SimpleNamespace(trace_px=trace, position_px=FiniteInterval.exact(9.5)) for trace in traces)
        shared = SimpleNamespace(polarity=-1, rays=rays)
        plan = SimpleNamespace(source_box=Box(0, 0, 31, 34), core_interval=(13, 15),
            original_trace_positions=traces, shared_face=shared, left_faces=(shared,), right_faces=(),
            stride=3, short_kernel=2, long_kernel=4)
        source = np.empty((34, 31, 3), dtype=np.uint16)
        source[:10] = (9000, 2000, 3000)
        source[10:22] = (5000, 6000, 7000)
        source[22:] = (9500, 1000, 3100)
        stock = np.zeros(source.shape[:2], dtype=bool)
        stock[10:22] = True
        scenes = np.zeros(source.shape[:2], dtype=np.int32)
        scenes[:10] = 1
        scenes[22:] = 2
        normals = np.vstack((np.eye(3), -np.eye(3)))
        planes = np.column_stack((normals, -normals @ np.array([5000, 6000, 7000]) - 32.0))
        sites = spectral_contact_candidates(plan, stock, scenes, (1, 2), 12)
        measured = measure_spectral_contact_faces(plan, source, sites, planes)
        self.assertEqual([tuple(s.cut_px for s in side) for side in measured], [(10,)*7, (22,)*7])
        self.assertTrue(verify_spectral_contact_faces(plan, sites, planes, measured))
        altered = replace(measured[1][0], original_rgb_hex="0" * len(measured[1][0].original_rgb_hex))
        self.assertFalse(verify_spectral_contact_faces(plan, sites, planes, (measured[0], (altered, *measured[1][1:]))))

        for trace in traces[:2]:
            stock[18, trace-1:trace+2] = False
        disconnected = spectral_contact_candidates(plan, stock, scenes, (1, 2), 12)
        self.assertIsNone(measure_spectral_contact_faces(plan, source, disconnected, planes))


if __name__ == "__main__":
    unittest.main()
