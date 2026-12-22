"""Original witness separation requires an entire stock crossing and two complete photo orders."""

from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_paired_partition_texture import _texture_cells
from x5crop.detection.photo_geometry.native_projected_head import _head_orders, _through_stock


def budget(visits=10**8):
    return NativeCompartmentBudget("source", "lane", available_value_visits=visits, persistent_input_bytes=0,
                                   maximum_temporary_bytes=10**8)


class ProjectedHeadTest(unittest.TestCase):
    def test_both_first_cells_must_exclude_the_witness_after_tilt(self):
        def row(t, region, first):
            return tuple(Row(cell=Box(t, x, t+8, x+8), trace=t, region=region, ordinal=k+1,
                             scene_parent_id=ObservationId(f"scene:{t}:{x}"), separate_from_stock=True)
                         for k, x in enumerate((first, 610, 980)))

        one, two = row(60, 0, 260), row(200, 2, 250)
        texture = Row(projected_ends=Row(chains=(one, two)), confirmed=one+two[1:-1])

        def orders(x):
            return _head_orders(texture, Span(125., 180.), 300, 5, (Box(65, x, 73, x+8),))

        self.assertEqual(len(orders(30)), 2)
        self.assertFalse(orders(45))
        texture.confirmed = one
        self.assertFalse(orders(30))
        same = row(80, 0, 255)
        texture.projected_ends = Row(chains=(one, same))
        texture.confirmed = one+same[1:-1]
        self.assertFalse(orders(30))

    def test_filled_edges_and_single_pixel_bridges_do_not_count(self):
        wall = Row(material=np.ones((12, 40), bool), original_stock_columns=(5, 35))
        self.assertTrue(_through_stock(wall, 3, (6, 29)))
        self.assertFalse(_through_stock(wall, 3, (4, 29)))
        wall.material[1:, 18] = False
        self.assertFalse(_through_stock(wall, 3, (6, 29)))
        wall.material[:3, 18] = True
        self.assertTrue(_through_stock(wall, 3, (6, 29)))
        wall.material[4:8] = False
        wall.material[8:, 18] = True
        self.assertFalse(_through_stock(wall, 3, (6, 29)))

    def test_rejected_ray_retains_its_original_rgb_without_charging_full_color_pass(self):
        image = np.full((25, 25, 3), 30000, dtype=np.uint16)
        image[0, 11, 1] = 55000
        inner = ((1, 11, ObservationId("patch"), Box(0, 0, 25, 25), 0),)
        query = Row(boundary_axis_scale_px_per_mm=Span(39., 40.))
        plane = np.column_stack((np.eye(3), np.full(3, -6500.)))

        def read(work, replay=None):
            return _texture_cells(None if replay else image, query, Row(original_medians=()), inner, (),
                (plane,)*3, np.full(3, 7000), np.full(3, 55000), work, 0, replay)

        work = budget()
        originals, confirmed, outer = read(work)
        self.assertEqual(len(work.steps), 1)
        self.assertFalse(confirmed or outer)
        self.assertEqual(bytes.fromhex(originals[0]), image.astype("<u2").tobytes())
        self.assertEqual(read(budget(), Row(original_cells=originals)), (originals, [], []))
        self.assertIsNone(read(budget(work.steps[0].value_visit_bound-1)))
        with self.assertRaises(ValueError):
            read(budget(), Row(original_cells=()))
