"""An enclosing front needs original connected exterior and occupied photo evidence."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.native_photo_exterior_front import (
    PhotoExteriorCell, PhotoExteriorPlan, PhotoExteriorRay, measured_exterior_witness,
    observe_photo_exterior, replay_photo_exterior_read,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack, _unpack
from x5crop.detection.photo_geometry.native_scoped_carrier_extent import (
    ScopedCarrierExtentPlan, ScopedCarrierExtentRead, ScopedCarrierSide, observe_scoped_carrier_extent,
    HeightContinuation, continued_height_trace, validate_scoped_carrier_extent,
)


class NativePhotoExteriorFrontTest(unittest.TestCase):
    def setUp(self):
        self.pixels = np.full((90, 84, 3), (62000, 63000, 61000), dtype=np.uint16)
        self.pixels[30:] = (12000, 13000, 14000)
        interval = FiniteInterval(29.5, 30.5)
        traces = (10, 36, 66)
        rays = tuple(PhotoExteriorRay(ObservationId(f'front-{trace}'), trace, interval) for trace in traces)
        cells = tuple(PhotoExteriorCell(ObservationId(f'scene-{index}'),
            Box(trace-3, 50, trace+3, 62), index) for index, trace in enumerate(traces))
        self.plan = PhotoExteriorPlan('source', 'scope', ObservationId('front-edge'), BoundaryRole.TOP,
            'top-query', 90, Box(0, 0, 84, 70), 4, 4, 6, rays, cells)

    def test_replay_requires_the_original_connected_front(self):
        read, _ = observe_photo_exterior(self.pixels, self.plan)
        self.assertIsNotNone(read.front)
        self.assertEqual(read.front.fronts, (FiniteInterval(29.5, 29.5),) * 3)
        self.assertEqual(replay_photo_exterior_read(read, self.plan)[0], read)

        shape = self.plan.read_box.height, self.plan.read_box.width
        disconnected = _unpack(read.classified_exterior_mask_hex, shape)
        disconnected[0] = False
        with self.assertRaisesRegex(ValueError, 'original front or connected scene'):
            replay_photo_exterior_read(replace(read, classified_exterior_mask_hex=_pack(disconnected)), self.plan)
        with self.assertRaisesRegex(ValueError, 'original front or connected scene'):
            replay_photo_exterior_read(replace(read, front=None), self.plan)

    def test_an_outside_response_cannot_discard_possible_material(self):
        identity = ObservationId('alternative-peak')
        alternative = SimpleNamespace(role=BoundaryRole.TOP, observation_id=ObservationId('alternative-edge'),
                                      transition_ids=(identity,))
        point = SimpleNamespace(query_id=self.plan.query_id, transition_id=identity, trace_coordinate_px=36, peak_source=(),
                                physical_position_interval_px=FiniteInterval(14.5, 15.5))
        self.pixels[14:17, 35:38] = (12000, 13000, 14000)
        _, exterior = observe_photo_exterior(self.pixels, self.plan)
        self.assertEqual(measured_exterior_witness(self.plan, alternative, (point,), exterior), identity)

        self.pixels[12:19, 35:38] = (12000, 13000, 14000)
        _, exterior = observe_photo_exterior(self.pixels, self.plan)
        self.assertIsNone(measured_exterior_witness(self.plan, alternative, (point,), exterior))

    def test_unseparated_rgb_preserves_a_negative_read(self):
        self.pixels[:] = self.pixels[0, 0]
        read, exterior = observe_photo_exterior(self.pixels, self.plan)
        self.assertIsNone(exterior)
        self.assertTrue(read.rgb_profiles)
        self.assertIsNone(read.classified_exterior_mask_hex)
        self.assertEqual(replay_photo_exterior_read(read, self.plan), (read, None))

    def test_carrier_protection_reuses_the_original_fronts_across_the_full_span(self):
        sides = self._paired_carrier_fronts()
        expanded = ScopedCarrierExtentPlan(FiniteInterval(-.5, 83.5), 90, (0, 84), sides)
        protection = observe_scoped_carrier_extent(self.pixels, expanded)
        self.assertEqual(protection.protected_normal_interval_px, FiniteInterval(25.5, 63.5))
        validate_scoped_carrier_extent(protection, expanded)

        self.pixels[:, :5] = self.pixels[0, 0]
        incomplete = observe_scoped_carrier_extent(self.pixels, expanded)
        self.assertIsNone(incomplete.protected_normal_interval_px)
        validate_scoped_carrier_extent(incomplete, expanded)

        mask = _unpack(protection.classified_masks_hex[0], (sides[0].original.front_read_rows, 84))
        mask[10, 16] = False
        changed = replace(protection, classified_masks_hex=(_pack(mask), protection.classified_masks_hex[1]))
        with self.assertRaisesRegex(ValueError, 'same-source original front pixels'):
            validate_scoped_carrier_extent(changed, expanded)

    def test_complete_exterior_prefix_keeps_even_one_unclassified_source_pixel(self):
        sides = self._paired_carrier_fronts()
        original = ScopedCarrierExtentPlan(FiniteInterval(-.5, 83.5), 90, (0, 84), sides)
        strict = replace(original, preserve_all_non_exterior=True)
        self.pixels[8, 3] = (12000, 13000, 14000)
        result = observe_scoped_carrier_extent(self.pixels, strict)
        self.assertEqual(result.protected_normal_interval_px, FiniteInterval(3.5, 63.5))
        self.assertLess(strict.value_visit_bound, original.value_visit_bound)
        validate_scoped_carrier_extent(result, strict)

    def _paired_carrier_fronts(self):
        self.pixels[60:] = self.pixels[0, 0]
        cells = tuple(replace(cell, oriented_box=replace(cell.oriented_box, top=45, bottom=55))
                      for cell in self.plan.occupied_cells)
        top = replace(self.plan, read_box=Box(5, 0, 75, 63), occupied_cells=cells)
        bottom = replace(top, role=BoundaryRole.BOTTOM, query_id='bottom-query', observation_id=ObservationId('bottom'))
        sides = []
        for pixels, plan in ((self.pixels, top), (self.pixels[::-1], bottom)):
            read, _ = observe_photo_exterior(pixels, plan)
            front = read.front
            self.assertIsNotNone(front)
            sides.append(ScopedCarrierSide(plan, front.channel_direction, front.exterior_rgb_bound,
                                           front.classified_front_mask_sha256))
        return tuple(sides)

    def test_continued_height_retains_each_deviation_and_reserves_the_complete_rebuild(self):
        sides = self._paired_carrier_fronts()
        donor = ScopedCarrierExtentPlan(FiniteInterval(4.5, 76.5), 90, (4, 77), sides)
        pixels = np.pad(self.pixels, ((0, 0), (0, 100), (0, 0)), mode='edge')
        prior = observe_scoped_carrier_extent(pixels, donor)
        span = FiniteInterval(93.25, 151.5)
        trace = continued_height_trace(span, SimpleNamespace(maximum_width_px=63.), prior)
        extra = 5 + max(s.original.gap for s in sides)
        self.assertEqual(trace, FiniteInterval(93.25-extra, 151.5+extra))
        plan = ScopedCarrierExtentPlan(trace, 90, (76, 152+extra), sides, 76, True)
        height = HeightContinuation(FiniteInterval(8., 81.), 32768, 65536)
        continued = replace(plan, height_continuation=height)
        self.assertEqual(continued.value_visit_bound, plan.value_visit_bound+32768)
        self.assertEqual(continued.temporary_byte_bound, plan.temporary_byte_bound+65536)
        for invalid in (dict(preserve_all_non_exterior=False),
                        dict(height_continuation=replace(height, composition_work=0)),
                        dict(height_continuation=replace(height, original_normal=FiniteInterval(-1., 81.)))):
            with self.assertRaises(ValueError):
                replace(continued, **invalid)
        clean = observe_scoped_carrier_extent(pixels, continued, prior=prior)
        pixels[16, 151+extra] = pixels[31, 40]
        altered = observe_scoped_carrier_extent(pixels, continued, prior=prior)
        self.assertLess(altered.protected_normal_interval_px.minimum, clean.protected_normal_interval_px.minimum)
        validate_scoped_carrier_extent(altered, continued, prior=prior)
        pixels[:, 80] = pixels[0, 0]
        broken = observe_scoped_carrier_extent(pixels, continued, prior=prior)
        self.assertIsNone(broken.protected_normal_interval_px)

    def test_adjacent_carrier_reuses_exact_overlap_and_requires_connected_new_material(self):
        self.pixels[22:30, 5:8] = self.pixels[30, 30]
        # Bind the original pixel history before requesting the neighboring target.
        sides = self._paired_carrier_fronts()
        previous_plan = ScopedCarrierExtentPlan(FiniteInterval(4.5, 76.5), 90, (4, 77), sides)
        # Leave room to measure a fresh target farther on the same carrier.
        self.pixels = np.pad(self.pixels, ((0, 0), (0, 69), (0, 0)), mode='edge')
        continuation = ScopedCarrierExtentPlan(FiniteInterval(75.5, 152.5), 90, (75, 153), sides, 76)
        prior = observe_scoped_carrier_extent(self.pixels, previous_plan)
        new = observe_scoped_carrier_extent(self.pixels, continuation, prior=prior)
        self.assertEqual(prior.protected_normal_interval_px, FiniteInterval(17.5, 63.5))
        self.assertEqual(new.protected_normal_interval_px, FiniteInterval(25.5, 63.5))
        validate_scoped_carrier_extent(new, continuation, prior=prior)
        ScopedCarrierExtentRead(2, 1, continuation, new)
        with self.assertRaisesRegex(ValueError, 'original Frame or adjacent body'):
            ScopedCarrierExtentRead(2, 2, continuation, new)
        with self.assertRaisesRegex(ValueError, 'lost its previous body'):
            validate_scoped_carrier_extent(new, continuation)

        mask = _unpack(new.classified_masks_hex[0], (sides[0].original.front_read_rows, 78))
        mask[10, 76 - 75] = False
        changed = replace(new, classified_masks_hex=(_pack(mask), new.classified_masks_hex[1]))
        with self.assertRaisesRegex(ValueError, 'previously measured source pixel'):
            validate_scoped_carrier_extent(changed, continuation, prior=prior)

        self.pixels[:, 80] = self.pixels[0, 0]
        disconnected = observe_scoped_carrier_extent(self.pixels, continuation, prior=prior)
        self.assertIsNone(disconnected.protected_normal_interval_px)
        validate_scoped_carrier_extent(disconnected, continuation, prior=prior)


if __name__ == '__main__':
    unittest.main()
