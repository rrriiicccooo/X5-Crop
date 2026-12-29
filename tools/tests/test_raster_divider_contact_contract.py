from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage
from x5crop.detection.photo_geometry.native_optical_compartments import OpticalStockCorePlan, optical_stock_wall
from x5crop.detection.photo_geometry.native_raster_divider_contact import (
    RasterDividerWall, coherent_raster_contacts, measure_raster_divider,
)
from x5crop.detection.photo_geometry.native_scanner_stock_partition import (
    measure_raster_stock_ends, raster_scanner_palette, scanner_stock_terminal_if_needed,
)
from x5crop.detection.photo_geometry.native_terminal_exterior_prefix import TerminalExteriorRead


def _budget(visits=10**8):
    return NativeCompartmentBudget('source', 'lane', available_value_visits=visits,
        persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class RasterDividerContactTest(unittest.TestCase):
    palette = (63456, 63457, 63458)

    def setUp(self):
        self.plan = OpticalStockCorePlan((1800, 32), (600, 608), (6, 14, 22), 2, (3, 5, 2))
        self.rgb = np.full((8, 32, 3), 101, dtype=np.uint16)
        self.rgb[:, -5:] = self.palette
        self.mask = self.rgb[:, :, 0] == 101

    def _wall(self, first=600):
        return optical_stock_wall(replace(self.plan, core_interval=(first, first + 8)),
            self.rgb, self.mask, _budget(), ordinal_raster_contact=True)

    def test_paired_reference_must_lie_entirely_in_the_measured_stock_component(self):
        def wall(start):
            return optical_stock_wall(self.plan, self.rgb, self.mask, _budget(), ordinal_raster_contact=True,
                original_ray_windows=((14, start, 607),), require_complete_ray_windows=True)
        self.assertIsNotNone(wall(601))
        self.assertIsNone(wall(599))
        self.mask[4, 14] = False
        self.assertIsNone(wall(601))

    def test_direct_contact_is_not_a_second_exterior_or_a_terminal(self):
        self.assertIsNone(optical_stock_wall(self.plan, self.rgb, self.mask, _budget()))
        # A registered face pair may check wider optical contacts, but
        # cannot close a clipped rail by treating it as a scanner exterior.
        self.assertIsNone(optical_stock_wall(self.plan, self.rgb, self.mask, _budget(),
                                            include_exact_rails=True, recheck_optical_contacts=True))
        wall = self._wall()
        self.assertIsInstance(wall, RasterDividerWall)
        self.assertIsNone(wall.exact_anchor)
        self.assertEqual(wall.contact.normal_interval, (600, 608))
        self.assertTrue(wall.material.all())
        self.assertFalse(self.mask[:, -1].any())
        other = self._wall(1200)
        self.assertTrue(coherent_raster_contacts((wall.contact, other.contact)))
        self.assertFalse(coherent_raster_contacts((wall.contact, wall.contact)))
        self.assertFalse(coherent_raster_contacts((wall.contact, replace(other.contact,
            opposite_exterior_rgb=(63456, 63457, 63459)))))
        self.rgb, self.mask = self.rgb[:, ::-1], self.mask[:, ::-1]
        opposite = self._wall(1200).contact
        self.assertTrue(opposite.raster_increasing)
        self.assertFalse(coherent_raster_contacts((wall.contact, opposite)))

    def test_literal_opaque_band_needs_both_faces_and_a_contiguous_run(self):
        plan = OpticalStockCorePlan((1800, 128), (600, 608), (36, 64, 92), 3, (10, 16, 3))
        rgb = np.full((8, 128, 3), 60000, dtype=np.uint16)
        rgb[:, 23] = 47000
        rgb[:, 24:27] = 0
        rgb[:, 27:31] = 16000
        rgb[:, 31:104] = 6000
        stock = rgb[:, :, 0] == 6000

        def wall(pixels, work, *, paired=True, reverse=False):
            step = -1 if reverse else 1
            return optical_stock_wall(plan, pixels[:, ::step], stock[:, ::step], work, include_exact_rails=True,
                retain_connected_contacts=True, ordinal_raster_contact=True, require_complete_ray_windows=paired)

        self.assertIsNone(wall(rgb, _budget(), paired=False))
        work = _budget()
        measured = wall(rgb, work)
        self.assertIsNotNone(measured)
        self.assertEqual(measured.original_stock_columns, (31, 104))
        self.assertTrue(measured.material[:3].all())
        self.assertFalse(stock[:, 30].any())
        self.assertEqual(wall(rgb, _budget(), reverse=True).original_stock_columns, (24, 97))
        self.assertIsNone(wall(rgb, _budget(sum(s.value_visit_bound for s in work.steps) - 1)))
        for column, code in ((25, 1), (27, 0), (29, 65535)):
            changed = rgb.copy()
            changed[2::3, column, 0] = code
            if column == 27:
                changed[2::3, column] = 0
            with self.subTest(column=column):
                self.assertIsNone(wall(changed, _budget()))

    def test_recheck_measures_every_pixel_between_the_exterior_and_connected_stock(self):
        plan = OpticalStockCorePlan((1800, 128), (600, 608), (36, 64, 92), 3, (10, 16, 3))
        rgb = np.full((8, 128, 3), 60000, dtype=np.uint16)
        rgb[:, 0] = 59000
        rgb[:, 24:29] = 0
        rgb[:, 29:104] = 6000
        stock = rgb[:, :, 0] == 6000

        def wall(pixels, work, ordinal=True):
            return optical_stock_wall(plan, pixels, stock, work, include_exact_rails=True,
                                      retain_connected_contacts=True, ordinal_raster_contact=ordinal)

        self.assertIsNone(wall(rgb, _budget(), False))

        def registered(pixels, work):
            return optical_stock_wall(plan, pixels, stock, work, include_exact_rails=True,
                                      full_stock_out=[], recheck_optical_contacts=True)

        paired_work = _budget()
        paired = registered(rgb, paired_work)
        self.assertIsNotNone(paired)
        self.assertTrue(paired.material.all())
        self.assertEqual([s.stage for s in paired_work.steps], [
            NativeCompartmentStage.STOCK_OPTICAL_BRIDGE, NativeCompartmentStage.STOCK_OPTICAL_BRIDGE_RECHECK,
        ])
        unpaid = _budget(sum(s.value_visit_bound for s in paired_work.steps) - 1)
        self.assertIsNone(registered(rgb, unpaid))
        self.assertEqual(len(unpaid.steps), 1)
        work = _budget()
        observed = wall(rgb, work)
        self.assertIsNotNone(observed)
        self.assertTrue(observed.material.all())
        self.assertFalse(stock[:, 28].any())
        self.assertEqual(work.steps[-1].stage, NativeCompartmentStage.STOCK_OPTICAL_BRIDGE_RECHECK)
        self.assertIsNone(wall(rgb, _budget(sum(s.value_visit_bound for s in work.steps) - 1)))
        # An intervening pixel must not introduce a bright channel in the
        # stock flank. A broken run cannot be closed across alternate rows.
        for rows in (slice(None), slice(None, None, 2)):
            interrupted = rgb.copy()
            interrupted[rows, 28, 1] = 65535
            self.assertIsNone(wall(interrupted, _budget()))
            self.assertIsNone(registered(interrupted, _budget()))
        unrelated = rgb.copy()
        unrelated[:, :24, 2] = 0
        self.assertIsNone(wall(unrelated, _budget()))
        self.assertIsNone(registered(unrelated, _budget()))

    def test_interrupted_component_or_unsupported_contact_keeps_the_raster_open(self):
        self.mask[:, 15] = False
        self.assertIsNone(self._wall())
        self.mask[:, 15] = True
        self.mask[::2, :3] = False
        self.assertIsNone(self._wall())
        self.mask[::2, :3] = True
        self.rgb[::2, -5:] = (64000, 64001, 64002)
        self.assertIsNone(self._wall())
        self.rgb[:4, -5:] = (64000, 64001, 64002)
        self.rgb[4:, -5:] = self.palette
        self.assertIsNone(self._wall())
        self.rgb[:, -5:] = (64000, 64001, 101)
        self.assertIsNone(self._wall())
        self.assertIsNone(measure_raster_divider(self.plan, self.rgb, self.mask, _budget(0)))

    def test_clipped_transition_cannot_supply_direct_whole_axis_protection(self):
        direct = self._wall().contact, self._wall(900).contact
        self.mask[:, :2] = False
        self.rgb[:, 0], self.rgb[:, 1] = 4000, 1500
        clipped = self._wall(1200).contact
        self.assertTrue(coherent_raster_contacts((*direct, clipped)))
        query, divider = self._partition((*direct, clipped))
        self.assertIsNone(raster_scanner_palette(divider, query, 4))
        self.rgb[:, 0, 1] = 1000
        self.assertIsNone(self._wall())

    def _partition(self, contacts):
        scale = FiniteInterval.exact(80)
        query = SimpleNamespace(query_id='baseline', lane_id='lane', boundary_axis=BoundaryAxis.X,
            boundary_axis_scale_px_per_mm=scale, trace_axis_scale_px_per_mm=scale)
        spans = [(-.5, 599.5), (607.5, 1199.5), (1207.5, 1799.5)]
        if len(contacts) == 3:
            spans[1:2] = [(607.5, 899.5), (907.5, 1199.5)]
        compartments = tuple(SimpleNamespace(source_normal_extent_px=FiniteInterval(*span)) for span in spans)
        return query, SimpleNamespace(source_id='source', lane_id='lane', query_id='baseline',
            width_axis=BoundaryAxis.X, source_shape=(1800, 32),
            partition=SimpleNamespace(compartments=compartments, unassigned=()),
            connected_optical=SimpleNamespace(bounded_scene_read=object(), raster_contacts=contacts,
                                               raster_stock_pairs=()))

    def test_two_independent_bilateral_walls_can_confirm_a_short_exterior(self):
        self.mask[:, :5] = False
        self.rgb[:, :5] = self.palette
        direct = self._wall().contact, self._wall(900).contact
        self.assertTrue(all(wall.second_exterior_depths for wall in direct))
        self.rgb[:, 1:5] = 101
        self.mask[:, 1:5] = True
        narrow = self._wall(1200).contact
        self.assertTrue(narrow.narrow_exterior)
        self.assertFalse(coherent_raster_contacts((direct[0], narrow)))
        self.assertTrue(coherent_raster_contacts((*direct, narrow)))
        self.rgb[::2, 0, 1] -= 1
        self.assertIsNone(self._wall())

    def test_bilateral_reference_retains_the_entire_clipped_strip_for_both_photos(self):
        self.mask[:, :5] = False
        self.rgb[:, :5] = self.palette
        direct = self._wall().contact, self._wall(900).contact
        self.rgb[:, :5] = 101
        self.mask[:, 2:5] = True
        self.rgb[:, 0], self.rgb[:, 1] = 4000, 1500
        clipped = self._wall(1200).contact
        self.assertTrue(clipped.clipped)
        self.assertFalse(clipped.second_exterior_depths)
        self.assertEqual(clipped.opposite_exterior_rgb, self.palette)
        query, divider = self._partition((*direct, clipped))
        pixels = np.full((1800, 32, 3), 900, dtype=np.uint16)
        pixels[:101] = pixels[-95:] = self.palette
        proof = measure_raster_stock_ends(pixels, query, divider, 4, 500, _budget())
        self.assertEqual(proof.shared_contacts, ((3, FiniteInterval(1199.5, 1207.5)),))
        self.assertEqual(measure_raster_stock_ends(None, query, divider, 4, 500, _budget(), replay=proof), proof)

    def test_two_different_full_palettes_or_two_short_palettes_are_not_a_clipped_contact(self):
        self.mask[:, :5] = False
        self.rgb[:, :5] = (60000, 60001, 60002)
        self.assertIsNone(self._wall())
        self.mask[:, 1:-1] = True
        self.rgb[:, 1:-1] = 101
        self.assertIsNone(self._wall())

    def test_both_ends_replay_the_same_palette_keep_the_guard_and_charge_the_full_read(self):
        query, divider = self._partition((self._wall().contact, self._wall(1200).contact))
        pixels = np.full((1800, 32, 3), 900, dtype=np.uint16)
        pixels[:101] = pixels[-95:] = self.palette
        work = _budget()
        proof = measure_raster_stock_ends(pixels, query, divider, 3, 500, work)
        gap = SPEC.transition_gap_px(80)
        self.assertEqual(proof.photo_limits, (FiniteInterval(100.5 - gap, 599.5),
            FiniteInterval(607.5, 1199.5), FiniteInterval(1207.5, 1704.5 + gap)))
        replay = _budget()
        self.assertEqual(measure_raster_stock_ends(None, query, divider, 3, 500, replay, replay=proof), proof)
        self.assertEqual(replay.steps, work.steps)
        self.assertIsNone(measure_raster_stock_ends(pixels, query, divider, 3, 500, _budget(0)))
        pixels[-1, 17, 1] -= 1
        self.assertFalse(measure_raster_stock_ends(pixels, query, divider, 3, 500, _budget()).photo_limits)
        pixels[:] = self.palette
        self.assertFalse(measure_raster_stock_ends(pixels, query, divider, 3, 500, _budget()).photo_limits)
        divider.query_id = 'other'
        self.assertIsNone(measure_raster_stock_ends(pixels, query, divider, 3, 500, _budget()))

    def test_complete_partition_retains_both_guards_and_checks_each_measured_terminal(self):
        query, divider = self._partition((self._wall().contact, self._wall(1200).contact))
        pixels = np.full((1800, 32, 3), 900, dtype=np.uint16)
        pixels[:101] = pixels[-95:] = self.palette

        def terminal(increasing, rgb, front):
            plan = SimpleNamespace(source_id='source', lane_id='lane', query_id='baseline',
                source_shape=pixels.shape[:2], width_axis=BoundaryAxis.X, increasing=increasing)
            read = TerminalExteriorRead(rgb.astype('<u2').tobytes().hex(), (self.palette, front))
            return SimpleNamespace(plan=plan, full_exterior=read)

        first = terminal(False, pixels[:105], 100.5)
        last = terminal(True, pixels[-700:], 1704.5)
        stock = SimpleNamespace(attempts=(last,))
        self.assertIs(scanner_stock_terminal_if_needed(stock, None, query, 3), last)
        self.assertIsNone(scanner_stock_terminal_if_needed(stock, divider, query, 3))
        base = _budget()
        expected = measure_raster_stock_ends(pixels, query, divider, 3, 500, base)
        stock.attempts = (first, last)
        work = _budget()
        proof = measure_raster_stock_ends(pixels, query, divider, 3, 500, work, terminal_stock=stock)
        self.assertEqual(proof, expected)
        self.assertTrue(proof.photo_limits)
        self.assertLess(work.remaining_visits, base.remaining_visits)
        replay = _budget()
        self.assertEqual(measure_raster_stock_ends(None, query, divider, 3, 500, replay,
            terminal_stock=stock, replay=proof), proof)
        self.assertEqual(replay.steps, work.steps)
        short = _budget(work.available_value_visits - work.remaining_visits - 1)
        self.assertIsNone(measure_raster_stock_ends(pixels, query, divider, 3, 500, short, terminal_stock=stock))
        self.assertFalse(short.steps)

        damaged = pixels[-700:].copy()
        damaged[-98, 13, 1] -= 1
        wrong_source = terminal(True, pixels[-700:], 1704.5)
        wrong_source.plan.source_id = 'other'
        for invalid in (wrong_source, terminal(True, damaged, 1704.5), terminal(True, pixels[-700:], 1705.5)):
            stock.attempts = (first, invalid)
            failed = measure_raster_stock_ends(None, query, divider, 3, 500, _budget(),
                terminal_stock=stock, replay=proof)
            self.assertFalse(failed.photo_limits)
        stock.attempts = (first, last)
        first.full_exterior = replace(first.full_exterior, measured_front=((1, 2, 3), 100.5))
        self.assertFalse(measure_raster_stock_ends(pixels, query, divider, 3, 500, _budget(),
            terminal_stock=stock).photo_limits)
