"""An independently identified compartment must show two real scene rims before it measures H."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_raster_divider_contact import RasterDividerContact
from x5crop.detection.photo_geometry.native_raster_rim_height import measure_raster_rim_height


class RasterRimHeightTest(unittest.TestCase):
    def setUp(self):
        self.palette = (65100, 65101, 65102)
        self.pixels = np.zeros((360, 256, 3), dtype=np.uint16)
        self.pixels[:, 18:224] = 5000
        self.pixels[:, -12:] = self.palette
        self.traces = tuple(range(130, 231, 20))
        self.contact = RasterDividerContact((115, 120), False, self.palette, ((1, 12, 0),)*5)
        self.template = Record(frame_height_px=FiniteInterval(172., 224.))
        self.extents = tuple(FiniteInterval(x-.5, x+119.5) for x in (0, 120, 240))
        self.planes = (np.array([[1., 0., 0., 0.], [0., 1., 0., 0.], [0., 0., 1., 0.]]),)*3

    def read(self, *, replay=None, visits=10**8):
        self.work = NativeCompartmentBudget('source', 'lane', available_value_visits=visits,
            maximum_temporary_bytes=10**8, persistent_input_bytes=0)
        return measure_raster_rim_height(self.pixels if replay is None else None, Record(query_id="q"),
            256, self.traces, self.extents, 120., self.template, self.contact, self.planes, (8, 16, 2),
            self.work, replay=replay)

    def test_opposing_contacts_and_work_replay_in_both_scan_directions(self):
        measured = self.read()
        self.assertEqual(len(measured.observation_ids), 2)
        self.assertTrue(measured.measured_height_px.contains(206.))
        self.assertFalse(measured.measured_height_px.contains(256.))
        self.assertFalse(measured.attempts[0].supplemental_rays)
        work = self.work.steps
        self.assertEqual(self.read(replay=measured), measured)
        self.assertEqual(self.work.steps, work)
        self.pixels = self.pixels[:, ::-1]
        self.contact = replace(self.contact, raster_increasing=True)
        self.assertEqual(self.read().measured_height_px, measured.measured_height_px)
        self.assertIsNone(self.read(visits=0))
        limited = self.read(visits=sum(step.value_visit_bound for step in work)-1)
        self.assertFalse(limited.observation_ids)
        self.assertIsNone(limited.measured_height_px)

    def test_midpoints_keep_every_original_read_and_cannot_fill_two_holes(self):
        self.pixels[130, :18] = 5000
        measured = self.read()
        attempt, = measured.attempts
        self.assertIsNotNone(measured.measured_height_px)
        self.assertIsNone(attempt.original_rays[0].top.contact)
        self.assertIsNotNone(attempt.original_rays[0].bottom.contact)
        self.assertEqual(tuple(r.trace for r in attempt.supplemental_rays), tuple(range(140, 221, 20)))
        self.assertEqual(self.read(replay=measured), measured)
        with self.assertRaises(ValueError):
            self.read(replay=replace(measured, attempts=(replace(attempt, supplemental_rays=()),)))
        self.pixels[140, :18] = 5000
        self.assertIsNone(self.read().measured_height_px)
        self.pixels[150, :18] = 5000
        self.assertFalse(self.read().attempts[0].supplemental_rays)

    def test_connected_material_and_scanner_are_not_interchangeable_with_an_image(self):
        self.pixels[:, :2] = self.palette
        self.assertIsNone(self.read().measured_height_px)
        self.pixels[:, :2] = 0
        self.pixels[:, 18:224] = self.palette
        self.assertIsNone(self.read().measured_height_px)
        self.pixels[:, 18:224] = 5000
        self.pixels[:, -12:] = 0
        self.assertIsNone(self.read().measured_height_px)

    def test_replay_checks_central_pixels_and_prior_even_when_the_fit_exists(self):
        measured = self.read()
        attempt, = measured.attempts
        ray, *other = attempt.original_rays
        raw = ray.top.original_column_hex
        top = replace(ray.top, original_column_hex="0100"+raw[4:])
        changed = replace(attempt, original_rays=(replace(ray, top=top), *other))
        with self.assertRaisesRegex(ValueError, "central ray"):
            self.read(replay=replace(measured, attempts=(changed,)))
        with self.assertRaises(ValueError):
            self.read(replay=replace(measured, observation_ids=measured.observation_ids[::-1]))
        self.template.frame_height_px = FiniteInterval(172., 194.)
        self.assertIsNone(self.read().measured_height_px)
