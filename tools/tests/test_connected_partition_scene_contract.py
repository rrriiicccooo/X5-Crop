"""Tail continuity, measured original cells and complete evidence on both sides."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_cross_stock import _stock_links, measure_cross_stock
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_connected_partition_scenes import (
    ConnectedPartitionSceneRead, _cross_scene_cells, _tail_depths, complete_scene_sides, measure_connected_partition_scenes,
)
from x5crop.detection.photo_geometry.native_guarded_divider_scenes import (
    GuardedDividerSceneRead, _inside_original_rails,
)
from x5crop.detection.photo_geometry.native_paired_roles import InteriorSceneSideRead


class ConnectedPartitionSceneTest(unittest.TestCase):
    def test_film_base_connection_requires_every_original_ray_and_both_ends(self):
        pixels = np.full((32, 3, 5, 3), 1000, dtype=np.uint16)
        planes = np.asarray(paired_stock_color_planes(np.full((3, 3), 1000.)))
        def connected():
            return _stock_links(pixels, planes, (4, 8, 2))
        pixels[7, 0, 2] = 28000
        self.assertTrue(connected())
        for index in (0, -1):
            pixels[index, 2, 0] = 28000
            self.assertFalse(connected())
            pixels[index, 2, 0] = 1000
        pixels[10, 1, :3] = 28000
        self.assertFalse(connected())
        pixels[10, 1] = 1000
        for i in range(5):
            pixels[10+i, 1, i] = 28000
        self.assertFalse(connected())

    def test_stock_cut_replays_both_original_overlaps_and_rejects_a_broken_link(self):
        source = np.full((128, 180, 3), 1000, dtype=np.uint16)
        source[:, :30] = source[:, -30:] = 65000
        planes = np.asarray(paired_stock_color_planes(np.full((3, 3), 1000.)))
        bounds = (Record(extent=Box(0, 0, 180, 20)), Record(extent=Box(0, 110, 180, 120)))
        wall = Record(first=30, material=np.ones((10, 180), dtype=bool), support=FiniteInterval(30., 39.),
            exact_anchor=Record(trace_px=35, exterior_rgb=(65000,)*3))
        def read(saved=None, budget=50_000_000):
            work = NativeCompartmentBudget('source', 'lane', available_value_visits=budget,
                persistent_input_bytes=0, maximum_temporary_bytes=20_000_000)
            return measure_cross_stock(source if saved is None else None, (wall,), (_rgb_bytes(source[30:40]),),
                bounds, (50, 80, 125), (12, 80, 117), (128, 180), (8, 16, 2), planes, work, replay=saved)
        self.assertEqual(read(budget=1), ())
        result, = read()
        self.assertTrue(result.connected)
        self.assertEqual(result.trace, 80)
        saved = Record(stock_reads=(result,))
        self.assertEqual(read(saved), saved.stock_reads)
        for wrong in ('ffff' + result.link_rgb_hex[4:], result.link_rgb_hex[:-4] + 'ffff'):
            with self.assertRaisesRegex(ValueError, 'overlapping'):
                read(Record(stock_reads=(replace(result, link_rgb_hex=wrong),)))
        source[60, 78:83] = 24000
        rejected, = read()
        self.assertFalse(rejected.connected)
        self.assertEqual(read(Record(stock_reads=(rejected,))), (rejected,))

    def setUp(self):
        self.plan = Record(kernels=(4, 8, 2), cell_stride=16, cell_count=4, source_trace_length=78,
                           row_counts=(48, 48), source_normal_length=128)
        self.source = np.full((78, 128, 3), 9000, dtype=np.uint16)
        self.source[:, :20] = 65000
        self.source[:, -20:] = 65000
        self.depths = tuple(np.full(4, 20, dtype='<u4') for _ in range(2))
        self.cell = Box(30, 64, 46, 72)

    def test_read_the_last_full_tile_and_replay_both_rails(self):
        self.assertFalse(_inside_original_rails(self.cell, self.plan, self.depths))
        blocks, depths = _tail_depths(self.source, self.plan, self.depths, ())
        self.assertEqual(len(blocks), 2)
        self.assertTrue(_inside_original_rails(self.cell, self.plan, depths))
        saved, replay = _tail_depths(None, self.plan, self.depths, blocks)
        self.assertEqual(blocks, saved)
        np.testing.assert_array_equal(replay, depths)
        with self.assertRaises(ValueError):
            _tail_depths(None, self.plan, self.depths, blocks[:1])

    def test_original_cross_cells_use_both_rail_limits_and_replay_rejected_tiles(self):
        self.plan.rails = (Record(outward_rgb_minimum=(65000,)*3),)*2
        sides = (InteriorSceneSideRead(1, False, (0, 1, 2)), InteriorSceneSideRead(1, True, (3, 4, 5)))
        roles = Record(original_witnesses=tuple((Box(i, x, i+4, x+4), i) for x in (4, 55) for i in range(3)))
        ceiling = np.full((128, 3), 1000)
        planes = np.array([[1., 0., 0., -1000.]])
        # Center a bright square on each high-side read. Its four internal
        # samples have equal gradient energy in both axes. The low side stays flat.
        for center in (24, 44):
            self.source[center-2:center+2, 100:104] = 32000
        def run(saved=None, allowed=True):
            return _cross_scene_cells(self.source if saved is None else None, self.plan, self.depths,
                sides, roles, ceiling, planes, (4, 24, 44, 60), 8, Record(reserve=lambda *a, **k: allowed), 100,
                None if saved is None else ConnectedPartitionSceneRead((), None, saved))
        measured = run()
        self.assertEqual([c.trace for c in measured], [24, 24, 44, 44])
        self.assertEqual([c.confirmed for c in measured], [False, True, False, True])
        self.assertEqual(measured, run(measured))
        self.assertFalse(run(allowed=False))
        for altered in (measured[1:], measured[:-1], (*measured, measured[0])):
            with self.assertRaises(ValueError):
                run(altered)
        ceiling[100] = 65535
        self.assertFalse(any(c.confirmed for c in run(measured)))

    def test_no_extrapolation_if_a_single_cut_is_missing_or_moved(self):
        for position in (0, 23):
            pixels = self.source.copy()
            pixels[-14:, :40] = 9000
            pixels[-14:, :position] = 65000
            blocks, depths = _tail_depths(pixels, self.plan, self.depths, ())
            self.assertEqual(len(blocks), 2)
            self.assertFalse(_inside_original_rails(self.cell, self.plan, depths))
        for size in (64, 65, 75):
            self.plan.source_trace_length = size
            self.assertEqual(_tail_depths(None, self.plan, self.depths, ())[0], ())

    def test_all_regions_and_distinct_parents_must_belong_to_their_own_photo(self):
        sides = tuple(InteriorSceneSideRead(1 + i//2, bool(i%2), (3*i, 3*i+1, 3*i+2)) for i in range(6))
        def read(items):
            return ConnectedPartitionSceneRead((), GuardedDividerSceneRead((), items))
        roles = Record(compartments=tuple(Record(ordinal=i+1, witness_indices=tuple(range(6*i, 6*i+6)))
                                         for i in range(3)),
                       original_witnesses=tuple((Box(4, y, 6, y+2), r) for y in range(0, 60, 10) for r in range(3)),
                       original_scene_parents=tuple(ObservationId(f"original:{i}") for i in range(18)))
        self.assertEqual(complete_scene_sides(read(sides), roles), sides)
        for changed in (sides[:-1], sides[::-1], (*sides[:-1], replace(sides[-1], witnesses=(15, 16))),
                        (*sides[:-1], replace(sides[-1], witnesses=(0, 16, 17))),
                        (*sides[:-1], replace(sides[-1], witnesses=(17, 16, 15)))):
            self.assertFalse(complete_scene_sides(read(changed), roles))
        roles.original_scene_parents = (*roles.original_scene_parents[:-1], roles.original_scene_parents[0])
        self.assertFalse(complete_scene_sides(read(sides), roles))

    def test_different_exteriors_or_unpaid_work_cannot_read_any_scene(self):
        wall = Record(exact_anchor=Record(exterior_rgb=(1, 2, 3)), material=np.ones((2, 128), dtype=bool))
        other = Record(exact_anchor=Record(exterior_rgb=(1, 2, 4)))
        roles = Record(compartments=(1, 2, 3), original_witnesses=())
        for walls in ((wall,), (wall, other), (wall, wall)):
            self.assertIsNone(measure_connected_partition_scenes(None, walls, (), roles, (), None, None,
                Record(plan=self.plan), self.depths, Record(reserve=lambda *a, **kw: False)))
