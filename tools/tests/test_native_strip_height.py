"""Independent source columns, carrier provenance and bounded common height refinement."""

from dataclasses import replace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.native_carrier_extent import (
    CarrierExteriorObservation, CarrierExteriorPlan, CarrierSideObservation, CarrierSidePlan,
)
from x5crop.detection.photo_geometry.native_exterior_cross_support import observe_exterior_cross
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack
from x5crop.detection.photo_geometry.native_strip_height import (
    StripHeightPlan, StripHeightRead, StripSlot, strip_protections, strip_reference,
)


class StripHeightTest(unittest.TestCase):
    def setUp(self):
        self.rgb = (65534, 65450, 65402)
        self.image = np.full((80, 100, 3), self.rgb, np.uint16)
        self.image[15:-17] = 4096
        self.slots = (StripSlot(1, Span(8, 27), Span(9, 68), (5, 30)),
                      StripSlot(3, Span(68, 87), Span(8, 69), (65, 90)))
        self.plan = StripHeightPlan(80, (5, 90), self.rgb, (19, 20), 2, self.slots, 16384, 32768)

    def test_first_difference_in_any_channel_is_local_to_the_affected_photos(self):
        self.image[11, 5, 1] -= 1
        self.image[-14, 89, 2] += 1
        for pixels in (self.image, np.ascontiguousarray(self.image.transpose(1, 0, 2)).transpose(1, 0, 2)):
            observation = observe_exterior_cross(pixels, self.plan)
            self.assertEqual([p.protected_normal_interval_px for _, p in strip_protections(self.plan, observation)],
                             [Span(8.5, 64.5), Span(12.5, 68.5)])
            read = StripHeightRead(2, 2, self.plan, observation, (1, 3))
            self.assertLess(read.retained_byte_bound, self.plan.temporary_byte_bound)
            self.assertGreater(self.plan.value_visit_bound, self.plan.composition_work)
            with self.assertRaises(ValueError):
                replace(read, applied_frame_ordinals=(1, 2, 3))
            with self.assertRaises(ValueError):
                replace(read, observation=replace(observation, first_changes_hex=observation.first_changes_hex[:-8]))
            with self.assertRaises(ValueError):
                replace(read, observation=replace(observation, rail_maxima=(self.rgb, self.rgb)))

    def test_broken_rail_between_photos_or_unmeasurable_prefix_does_not_tighten(self):
        for row in (19, -22):
            pixels = self.image.copy()
            pixels[row, 44, 0] = self.rgb[0]
            self.assertIsNone(observe_exterior_cross(pixels, self.plan))
        self.image[0, 9, 0] -= 1
        self.assertIsNone(observe_exterior_cross(self.image, self.plan))
        self.assertEqual(list(strip_protections(self.plan, None)), [])
        with self.assertRaises(ValueError):
            replace(self.plan, source_trace_interval=(6, 90))
        with self.assertRaises(ValueError):
            observe_exterior_cross(self.image.transpose(1, 0, 2), self.plan)

    def test_both_anchor_tiles_and_both_sides_must_confirm_the_measured_body(self):
        side = CarrierSidePlan("top", Span(8, 20), 25, 7, 2)
        plan = CarrierExteriorPlan(80, (30, 60), Span(36, 55), 5, (2, 3),
            ((ObservationId("a"), 0), (ObservationId("b"), 5)), side, replace(side, query_id="bottom"))
        body = np.zeros((25, 5), bool)
        body[15:] = True
        contact = CarrierSideObservation("", "", (self.rgb,)*6, (self.rgb,)*6, (0, 5), 15, 15,
                                         ((0, _pack(body)), (5, _pack(body))), ())
        donor = CarrierExteriorObservation(plan, contact, replace(contact, last_signed_transition_row_px=16))
        self.assertEqual(strip_reference(donor), (self.rgb, (19, 20), 2))
        body[19, 4] = False
        for changes in (dict(exterior_anchor_cells=(0,)), dict(reference_maximum=((65535,)*3,)*6),
                        dict(body_tile_masks_hex=((0, _pack(body)), (5, _pack(body))))):
            self.assertIsNone(strip_reference(replace(donor, top=replace(contact, **changes))))
