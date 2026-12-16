"""Clipped stock gives a historical counterproof only after independent source measurements."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_raster_divider_contact import RasterDividerContact
from x5crop.detection.photo_geometry.native_raster_strip_texture import (
    RasterStripTexture, _central_cells, _distinct_scenes, measure_raster_strip_texture, shared_photo_extents,
)
from x5crop.detection.photo_geometry.native_scanner_stock_partition import (
    ScannerStockPartitionRead, raster_scanner_palette, read_stock_ends,
)


def budget(visits=10**8):
    return NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                  persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class RasterStripTextureTest(unittest.TestCase):
    def setUp(self):
        self.palette = (64101, 64100, 64002)
        self.shape = (2000, 40)
        self.rgb = np.zeros((*self.shape, 3), dtype=np.uint16)
        self.rgb[:80] = self.rgb[-81:] = self.rgb[:, -1] = self.palette
        self.contacts = tuple(RasterDividerContact((i, i+10), False, self.palette,
            ((int(i == 1500), 6, 2),)*10) for i in (500, 1000, 1500))
        parts = tuple(Record(source_normal_extent_px=FiniteInterval(a-.5, b-.5))
                      for a, b in ((0, 500), (510, 1000), (1010, 1500), (1510, 2000)))
        self.partition = Record(compartments=parts, unassigned=())
        scale = FiniteInterval.exact(72.)
        self.query = Record(boundary_axis_scale_px_per_mm=scale, trace_axis_scale_px_per_mm=scale,
                            query_id="q", lane_id="lane", boundary_axis="X")

    def _ends(self, replay=None):
        return read_stock_ends(self.rgb if replay is None else None, self.query, self.shape, self.partition,
            self.contacts, self.palette, 400., budget(), replay=replay, continuous_edge=-1)

    def test_entire_clipped_strip_is_preserved_twice_without_conferring_crop_authority(self):
        ends = self._ends()
        self.assertEqual(ends, self._ends(ends))
        self.assertEqual(ends.shared_contacts, ((3, FiniteInterval(1499.5, 1509.5)),))
        spans = shared_photo_extents(ends)
        self.assertEqual(spans[2].maximum, 1509.5)
        self.assertEqual(spans[3].minimum, 1499.5)
        self.assertFalse(shared_photo_extents(replace(ends, shared_contacts=((3, FiniteInterval(1498., 1501.)),))))
        optical = Record(raster_contacts=self.contacts, bounded_scene_read=True)
        divider = Record(query_id="q", lane_id="lane", width_axis="X",
                         partition=self.partition, connected_optical=optical)
        self.assertIsNone(raster_scanner_palette(divider, self.query, 4))

    def test_end_must_change_after_complete_exterior_and_agree_with_previously_read_edge(self):
        ends = self._ends()
        self.rgb[0, 7, 2] -= 1
        self.assertFalse(self._ends().photo_limits)
        self.rgb[:] = self.palette
        self.assertFalse(self._ends().photo_limits)
        depth = len(ends.first_end_rgb_hex) // (12*self.shape[1])
        self.rgb[0, -1, 2] -= 1
        with self.assertRaisesRegex(ValueError, "continuous edge"):
            self._ends(replace(ends, first_end_rgb_hex=_rgb_bytes(self.rgb[:depth])))

    def test_incomplete_one_sided_rail_and_unpaid_reads_cannot_supply_scene_evidence(self):
        inventory = Record(geometry=self.partition, shared_wall_cells=())

        def read(work, source=None, replay=None, contacts=None):
            return measure_raster_strip_texture(source, self.shape, self.query, None, inventory,
                self.partition, contacts or self.contacts, (), (), None, Record(count=4), work, replay=replay)

        self.assertIsNone(read(budget(0)))
        self.assertIsNone(read(budget(), contacts=(*self.contacts[:2], replace(self.contacts[2], narrow_exterior=True))))
        self.rgb[600, -1, 0] -= 1
        observed = read(budget(), self.rgb)
        self.assertIsNone(observed.ends)
        self.assertFalse(observed.scene_parents)
        self.assertEqual(observed, read(budget(), replay=observed))
        with self.assertRaises(ValueError):
            read(budget(), replay=replace(observed, edge_rgb_hex=observed.edge_rgb_hex[:-4]))

    def test_cell_choice_uses_full_cell_intersection_and_one_read_per_cell(self):
        cells = tuple((ObservationId(f"cell:{t}"), Box(0, t, 10, t+10)) for t in (10, 11, 21, 44, 55, 79, 80))
        part = Record(ordinal=1, witness_indices=range(len(cells)))
        chosen = _central_cells((part,), cells, (3, 8, 11), (FiniteInterval(-.5, 99.5),), 90.)
        self.assertEqual([(t, box.top) for _, t, _, box, _ in chosen], [(3, 11), (3, 44), (3, 79)])
        self.assertFalse(_central_cells((part,), cells, (3, 8, 11), (FiniteInterval(-.5, 99.5),), 55.))

    def test_spacing_all_regions_and_independent_parents_are_jointly_required(self):
        rays = tuple(GuardedSceneRay(i+1, t, ObservationId(f"cell:{i}:{t}"),
            Box(t, i*100, t+1, i*100+10), t, "ff", True) for i in range(4) for t in range(3))
        parents = _distinct_scenes(rays, 4, 89.)
        self.assertEqual(parents, tuple(r.scene_parent_id for r in rays))
        self.assertFalse(_distinct_scenes(rays, 4, 90.))
        self.assertFalse(_distinct_scenes(rays[1:], 4, 89.))
        duplicate = (*rays[:-1], replace(rays[-1], scene_parent_id=parents[0]))
        self.assertFalse(_distinct_scenes(duplicate, 4, 89.))
        receipt = RasterStripTexture("ff", self._ends(), ("ff",)*12, rays, parents)
        with self.assertRaises(ValueError):
            replace(receipt, confirmed=duplicate)
        with self.assertRaises(ValueError):
            replace(receipt, scene_parents=parents[::-1])
        with self.assertRaises(ValueError):
            replace(receipt, ends=ScannerStockPartitionRead("ff"))
