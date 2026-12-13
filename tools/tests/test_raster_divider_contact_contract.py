from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_optical_compartments import OpticalStockCorePlan, optical_stock_wall
from x5crop.detection.photo_geometry.native_raster_divider_contact import (
    RasterDividerWall, coherent_raster_contacts, measure_raster_divider,
)
from x5crop.detection.photo_geometry.native_scanner_stock_partition import (
    measure_raster_stock_ends, raster_scanner_palette,
)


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

    def test_direct_contact_is_not_a_second_exterior_or_a_terminal(self):
        self.assertIsNone(optical_stock_wall(self.plan, self.rgb, self.mask, _budget()))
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
            connected_optical=SimpleNamespace(bounded_scene_read=object(), raster_contacts=contacts))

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
