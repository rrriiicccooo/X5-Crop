"""The long spare-film read can only disprove a short, interior, one-sided assignment."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay, _interior_scene_plan
from x5crop.detection.photo_geometry.native_paired_partition_texture import PairedScanEnd
from x5crop.detection.photo_geometry.native_separated_partition import (
    SeparatedPartitionRead, _donor, _sampling_regions, _scene_chain, common_exterior,
)


def ray(ordinal, row):
    return GuardedSceneRay(ordinal, 10, ObservationId(f"scene:{row}"), Box(0, row, 20, row+10), 0, "ff", True)


class SeparatedPartitionTest(unittest.TestCase):
    def setUp(self):
        self.ends = tuple(PairedScanEnd("ff", ObservationId(key), ((4, 5), (5, 6))) for key in ("head", "tail"))
        self.rays = tuple(ray(i+1, row) for i, row in enumerate((20, 160, 300)))

    def test_scene_separation_includes_both_tilt_extremes_guard_and_entire_cell(self):
        a, b, c = self.rays
        keys = tuple(r.scene_parent_id for r in self.rays)
        self.assertEqual(_scene_chain((c, ray(1, 110), a, b), 3, 100., 100, 4), keys)
        self.assertFalse(_scene_chain(self.rays, 3, 100., 160, 4))
        self.assertFalse(_scene_chain(self.rays, 3, 100., 100, 9))
        self.assertFalse(_scene_chain(self.rays, 3, 122., 0, 4))
        self.assertFalse(_scene_chain((a, b), 3, 100., 100, 4))
        self.assertFalse(_scene_chain((a, b, replace(c, scene_parent_id=a.scene_parent_id)), 3, 100., 100, 4))
        self.assertFalse(_scene_chain((a, b, replace(c, separate_from_stock=False)), 3, 100., 100, 4))
        evidence = SeparatedPartitionRead(self.ends, "ff", ("ff",)*3, self.rays, keys)
        with self.assertRaises(ValueError):
            replace(evidence, chain=keys[::-1])
        with self.assertRaises(ValueError):
            replace(evidence, ends=self.ends[:1]*2)

    def test_spare_film_does_not_become_a_photo_or_replace_a_missing_end(self):
        parts = tuple(Record(source_normal_extent_px=FiniteInterval(a, b))
                      for a, b in ((-.5, 120.), (130., 246.), (256., 599.5)))
        template = Record(frame_width_px=FiniteInterval(100., 108.), pitch_px=FiniteInterval(100., 120.))
        self.assertEqual(_sampling_regions(parts, self.ends, 600, template, 3),
                         (FiniteInterval(20., 120.), FiniteInterval(130., 246.), FiniteInterval(256., 356.)))
        self.assertFalse(_sampling_regions(parts, self.ends, 380, template, 3))
        self.assertFalse(_sampling_regions(parts, self.ends, 360, template, 3))
        self.assertFalse(_sampling_regions(parts, self.ends[:1]*2, 600, template, 3))
        self.assertFalse(_sampling_regions(parts, (self.ends[0], PairedScanEnd("ff", None, ())), 600, template, 3))

    def test_both_limits_are_read_only_on_request_and_singletons_are_not_duplicated(self):
        cells = tuple((ObservationId(f"cell:{y}"), Box(0, y, 20, y+10)) for y in (2, 17, 40, 170, 340, 370))
        part = Record(ordinal=1, source_normal_extent_px=FiniteInterval(0., 400.), witness_indices=range(len(cells)))
        for both, expected in ((False, [2, 170, 340, 370]), (True, [2, 40, 170, 340, 370])):
            plan = _interior_scene_plan((part,), cells, (10,), both_extremes=both)
            self.assertEqual([box.top for _, _, _, box, _ in plan], expected)

    def test_different_scanner_backgrounds_or_an_unmeasured_rail_prevent_registration(self):
        wall = Record(used_optical_rails=True, exterior_anchor=Record(exterior_rgb=(300, 300, 301)))
        self.assertEqual(common_exterior([wall]*2), (300, 300, 301))
        self.assertIsNone(common_exterior([wall, Record(used_optical_rails=False)]))
        self.assertIsNone(common_exterior([wall, Record(used_optical_rails=True, exterior_anchor=None)]))
        other = Record(used_optical_rails=True, exterior_anchor=Record(exterior_rgb=(300, 300, 300)))
        self.assertIsNone(common_exterior([wall, other]))

    def test_wide_donor_is_prepaid_and_replay_requires_exact_overlap(self):
        scale = 72.
        query = Record(trace_axis_scale_px_per_mm=FiniteInterval.exact(scale))
        radius = (SPEC.local_window_px(scale)-1)//2
        pixels = np.full((10, 100, 3), 500, dtype=np.uint16)
        stock = Record(normal_windows=((50, 1, 9),), sample_radius=radius, planes=((0., 1., 0., -500.),),
                       original_rgb_hex=_rgb_bytes(pixels[1:9, 50-radius:51+radius]))

        def read(source=None, replay=None, visits=10**7):
            work = NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                          persistent_input_bytes=0, maximum_temporary_bytes=10**7)
            return _donor(source, pixels.shape[:2], query, stock, work, 4096, replay)

        self.assertEqual(read(visits=0), ("", (), None))
        original, planes, cap = read(pixels)
        self.assertEqual(len(planes), 3)
        replay = Record(donor_rgb_hex=original)
        encoded, repeated, limit = read(replay=replay)
        self.assertEqual(encoded, original)
        np.testing.assert_array_equal(limit, cap)
        for a, b in zip(planes, repeated, strict=True):
            np.testing.assert_array_equal(a, b)
        pixels[1, 50] += 1
        with self.assertRaises(ValueError):
            read(pixels)
        with self.assertRaises(ValueError):
            read(replay=Record(donor_rgb_hex=original[:-4]))
