"""Original end photos need independent signed contacts, scene identity and rail evidence."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

from x5crop.domain import Box, FiniteInterval, ObservationId
import numpy as np

from x5crop.detection.photo_geometry.native_terminal_partition_size import (
    _end_width, _terminal_core, _terminal_pair, _wall_pair, terminal_photo_witnesses,
)
from x5crop.detection.photo_geometry import native_guarded_raster_height as rim
from x5crop.detection.photo_geometry.native_guarded_raster_height import _connected_exterior_departures
from x5crop.detection.photo_geometry.native_aperture_rim import _RimConnectionWorkBound
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_rim_types import NativeApertureRimContact, NativeRimRead
from x5crop.detection.photo_geometry.native_terminal_exterior_prefix import terminal_exterior_read_interval
from x5crop.detection.photo_geometry.native_terminal_stock_faces import TerminalStockFaceEvidence
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis
from x5crop.detection.photo_geometry.robust_line_fit import physical_line_region
from tools.regression.native_divider_ordinal_validation import _verify_wall_mask
from tools.regression.native_terminal_stock_faces_validation import _validate_full_exterior_pixels


class TerminalFullExteriorTest(unittest.TestCase):
    def test_full_stock_box_may_extend_inward_beyond_the_registered_face_rays(self):
        for high in (False, True):
            x = 949 if high else 50
            plan = Row(increasing=high, source_shape=(1000, 45),
                outer_read_interval=(800, 1000) if high else (0, 200),
                source_box=Box(1, 700, 39, 998) if high else Box(1, 2, 39, 300),
                outer_face=Row(rays=(Row(position_px=FiniteInterval.exact(x)),)))
            self.assertEqual(terminal_exterior_read_interval(plan, 50.), (700, 1000) if high else (0, 300))
            plan.outer_read_interval = (x, 1000) if high else (0, x)
            self.assertIsNone(terminal_exterior_read_interval(plan, 50.))

    def test_every_column_including_the_last_partial_block_matches_the_original_tiff(self):
        pixels = np.arange(180 * 9 * 3, dtype='<u2').reshape(9, 180, 3).transpose(1, 0, 2)
        for high in (False, True):
            block = (pixels[-73:] if high else pixels[:73]).copy()
            _validate_full_exterior_pixels(pixels, high, block.tobytes().hex())
            block[-1, 4, 2] ^= 1
            with self.assertRaises(ValueError):
                _validate_full_exterior_pixels(pixels, high, block.tobytes().hex())
            with self.assertRaises(ValueError):
                _validate_full_exterior_pixels(pixels, high, 'ffff')


class TerminalPartitionHeightTest(unittest.TestCase):
    traces = (100, 180, 260, 340, 420, 500, 580)

    def _measure(self, *, fail_first=False, conflict=False, budget_failure=False, absent=False, replay=None):
        plan = Row(kernels=(4, 8, 2))
        query = Row(query_id="registered")
        template = Row(frame_height_px=FiniteInterval(90, 110))
        work = NativeCompartmentBudget("source", "lane", available_value_visits=10**8,
                                       maximum_temporary_bytes=10**8, persistent_input_bytes=0)

        def contact(x, side):
            y = (140 if side else 40) + (30 if conflict and x == 180 else 0)
            return NativeApertureRimContact(FiniteInterval.exact(y), (y-5, y), (), 5.)

        def read_ray(_pixels, x, side, *args):
            missing = (x, side) in {(100, 1), (180, 0), (260, 1), (420, 1)} or absent and x == 180
            return NativeRimRead("column", "patch", None if missing else contact(x, side))

        def connection(x, side, *args):
            if x == 260 and budget_failure:
                raise _RimConnectionWorkBound
            if x != 100 or fail_first:
                return None
            return rim.GuardedRimConnection(x, side, (1,), ((1, x),), contact(x, side))

        def rail(*_args):
            return rim.GuardedRasterRailRead(("", ""), ()), (plan,)

        with patch.object(rim, "_rim_ray", side_effect=read_ray), patch.object(
                rim, "_connected_rim_contact", side_effect=connection):
            return rim.measure_signed_rim_scopes(None if replay else object(), query, self.traces, template, work,
                ((3, 79, 601, None, None),), rail, (Row(radius_px=1, planes=()),), (), plan.kernels, replay)

    def test_combined_fit_preserves_original_missing_faces_and_replays_every_link(self):
        result = self._measure()
        self.assertTrue(result.measured_height_px.contains(100))
        attempt, = result.attempts
        self.assertIsNone(attempt.rays[0].bottom.contact)
        self.assertEqual([link.trace for link in attempt.original_connections], [100])
        self.assertGreater(len(attempt.supplemental_rays), 0)
        self.assertEqual(tuple(ray.trace for ray in attempt.supplemental_rays),
                         tuple(x + delta for x in (180, 260, 420) for delta in (-20, -10, 10, 20)))
        self.assertEqual(self._measure(replay=result), result)
        with self.assertRaises(ValueError):
            self._measure(replay=replace(result, attempts=(replace(attempt, original_connections=()),)))

    def test_no_fit_for_open_end_conflicting_one_sided_hit_missing_ray_or_unpaid_work(self):
        for failure in ("fail_first", "conflict", "absent", "budget_failure"):
            with self.subTest(failure=failure):
                result = self._measure(**{failure: True})
                self.assertIsNone(result.measured_height_px)
                self.assertFalse(result.observation_ids)
                if failure in ("absent", "budget_failure"):
                    self.assertFalse(result.attempts[0].supplemental_rays)


class TerminalPartitionWidthTest(unittest.TestCase):
    def setUp(self):
        self.traces = (10, 20, 30)
        self.query = Row(lane_id="lane", trace_positions_px=self.traces)
        self.ids = tuple(ObservationId(f"edge:{index}") for index in range(4))
        self.groups = tuple(ObservationId(f"material:{index}") for index in range(4))
        self.edges = {}
        for i, identity in enumerate(self.ids):
            x = (5, 35, 111, 143)[i]
            bounds = FiniteInterval(x-1, x+1)
            self.edges[identity] = Row(observation_id=identity, polarity=1 if i%2 == 0 else -1,
                transition_ids=tuple(ObservationId(f"raw:{i}:{t}") for t in self.traces),
                physical_line_region=physical_line_region(tuple((t, bounds) for t in self.traces), .01, 20.),
                trace_coordinates_px=self.traces, full_direction_interval_degrees=FiniteInterval(-1., 1.),
                effective_full_position_interval_px=bounds, measurement_basis=Basis.DIRECT_TRACE)

    def test_all_terminal_contacts_share_one_line_and_each_scene_stays_in_its_end(self):
        low = self.edges[self.ids[0]]
        parents = tuple(ObservationId(f"cell:{t}") for t in self.traces)
        cells = tuple(Row(spatial_region=i, content_observation_id=parent, box=Box(t, 12, t+2, 16))
                      for i, (parent, t) in enumerate(zip(parents, self.traces, strict=True)))
        candidates = {(cell.content_observation_id, cell.box) for cell in cells}
        contacts = tuple((t, FiniteInterval(4.5, 5.5)) for t in self.traces)
        evidence = TerminalStockFaceEvidence(1, (2,), 3, parents, attached_inner_contacts=contacts,
                                            attached_scene_boxes=tuple(cell.box for cell in cells))
        rays = tuple(Row(trace_px=t, transition_id=k) for t,k in zip(self.traces, low.transition_ids, strict=True))
        plan = Row(recovery=None, increasing=False, outer_material_id=self.groups[0], scene_cells=cells,
                   inner_face=Row(observation_id=self.ids[0], polarity=1, rays=rays))
        read = Row(evidence=evidence)
        attempt = Row(plan=plan, original_clipped_exterior_rgb_hex='', original_exterior_mask_hex='', stock_reads=(read,))

        def pair():
            return _terminal_pair(attempt, candidates, self.edges, self.traces)

        self.assertEqual(pair(), (self.ids[0], self.groups[0]))
        attempt.supported = True
        width, terminals = Row(evidence=True), Row(attempts=(attempt,))
        self.assertEqual(terminal_photo_witnesses(width, terminals, 6),
                         tuple((1, cell.box, cell.content_observation_id) for cell in cells))
        self.assertEqual(terminal_photo_witnesses(Row(evidence=None), terminals, 6), ())
        mismatched = replace(evidence, attached_scene_boxes=evidence.attached_scene_boxes[::-1])
        attempt.stock_reads = (read, Row(evidence=mismatched))
        self.assertIsNone(pair())
        self.assertEqual(terminal_photo_witnesses(width, terminals, 6), ())
        attempt.stock_reads = (read,)
        for altered in (contacts[:-1], ((10, FiniteInterval(9., 11.)), *contacts[1:]),
                        tuple((t, FiniteInterval(11., 12.)) for t in self.traces)):
            read.evidence = replace(evidence, attached_inner_contacts=altered)
            self.assertIsNone(pair())
        read.evidence = evidence
        attempt.original_clipped_exterior_rgb_hex = '00'
        self.assertIsNone(pair())
        attempt.original_clipped_exterior_rgb_hex = ''
        candidates.pop()
        self.assertIsNone(pair())

    def test_cross_height_peer_must_have_one_registered_parent_and_the_same_sign(self):
        direct = self.edges[self.ids[1]]
        peer_id = ObservationId("peer")
        peer = Row(**vars(direct))
        peer.measurement_basis = Basis.CROSS_HEIGHT_AGGREGATE
        peer.observation_id = peer_id
        self.edges[peer_id] = peer
        match = Row(final_edge_observation_id=direct.observation_id,
                    compatible_existing_edge_ids=(direct.observation_id,), support_observation_id=peer_id)

        def plan():
            return _wall_pair(0, True, Row(first=40), FiniteInterval(0., 41.), self.traces,
                              self.edges, (match,), 10.)

        self.assertEqual(plan(), (0, True, direct, peer))
        peer.polarity = 1
        self.assertIsNone(plan())
        peer.polarity = -1
        match.compatible_existing_edge_ids = self.ids[:2]
        self.assertIsNone(plan())

    def test_raw_reuse_and_missing_trace_never_supply_an_independent_width(self):
        ends = ((self.ids[0], self.groups[0]), (self.ids[-1], self.groups[-1]))
        faces = tuple(Row(original_edge_id=self.ids[i], material_group_id=self.groups[i],
                          samples=tuple(Row(trace=t, source_transition_ids=(key,))
                              for t,key in zip(self.traces, self.edges[self.ids[i]].transition_ids, strict=True)))
                      for i in (1, 2))

        def measured(direction=1):
            template = Row(direction=direction, frame_width_px=FiniteInterval(25., 40.))
            return _end_width('source', self.query, template, ends, faces, self.edges)

        self.assertEqual(tuple(p.width_px for p in measured().pairs),
                         (FiniteInterval(28., 32.), FiniteInterval(30., 34.)))
        self.assertEqual(measured(-1).pairs[0].start_observation_id, self.ids[3])
        saved = faces[1].samples
        faces[1].samples = saved[1:]
        self.assertIsNone(measured())
        faces[1].samples = saved
        faces[1].samples[0].source_transition_ids = self.edges[self.ids[0]].transition_ids
        self.assertIsNone(measured())

    def test_strip_must_exclude_each_original_boundary_and_span_every_trace(self):
        def face(values):
            return Row(rays=tuple(Row(trace_px=t, position_px=FiniteInterval(z-1, z+1))
                                  for t, z in zip(self.traces, values, strict=True)))

        left, right = face((12, 14, 12)), face((24, 26, 27))
        plan = Row(increasing=True, inner_face=left, outer_face=right, short_kernel=4)
        self.assertEqual(_terminal_core(plan, self.traces), (16, 20))
        plan.increasing, plan.outer_face, plan.inner_face = False, left, right
        self.assertEqual(_terminal_core(plan, self.traces), (19, 23))
        plan.short_kernel = 8
        self.assertIsNone(_terminal_core(plan, self.traces))
        plan.short_kernel = 4
        left.rays = left.rays[:-1]
        self.assertIsNone(_terminal_core(plan, self.traces))

    def test_dense_rail_requires_connected_exact_plateau_and_signed_step_in_every_column(self):
        rgb = (53000, 54000, 56000)
        rail = Row(outward_rgb_minimum=rgb, outward_rgb_maximum=rgb)
        patch = np.full((32, 76, 3), rgb, dtype=np.uint16)
        patch[16:] = 8000
        patch[4, :-1] = 13000

        def read():
            return _connected_exterior_departures(patch, (rail, rail), (3, 7, 2))

        self.assertEqual(read(), (16,))
        for row, col, value in ((4, -1, 13000), (13, 0, 13000), (16, 0, rgb),
                                (19, 0, rgb), (0, 11, 200), (16, 3, np.array(rgb)-257)):
            old = patch[row, col].copy()
            patch[row, col] = value
            self.assertEqual(read(), ())
            patch[row, col] = old
        rail.outward_rgb_maximum = (54000, 54000, 56000)
        self.assertEqual(read(), ())

    def test_ordinary_replay_rejects_an_incorrect_indexed_bit_in_the_last_tile(self):
        rgb = np.zeros((7, 35, 3), dtype=np.uint16)
        hull = np.asarray(((1., 0., 0., -1.),))
        mask = np.ones(rgb.shape[:2], dtype=bool)
        _verify_wall_mask(rgb, hull, mask)
        mask[-1, -1] = False
        with self.assertRaisesRegex(ValueError, 'full-facet'):
            _verify_wall_mask(rgb, hull, mask)
