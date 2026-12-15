"""Original RGB, scanner continuity and error bounds for the end aperture."""

from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_guarded_terminal_height import (
    _spectral_cuts, _supplement, _terminal_rail, terminal_rim_contact,
)
from x5crop.detection.photo_geometry.native_contact_spectral_faces import spectral_face_contrast
from x5crop.detection.photo_geometry.model import NATIVE_CODE


KERNELS = (4, 8, 2)
PLAN = Record(kernels=KERNELS, source_normal_length=200)
FLOOR = np.full(3, 50000)
PLANES = np.array(((1., 0., 0., -2000.), (-1., 0., 0., 500.)))
REFS = ((2, PLANES), (4, PLANES))


def _patch():
    patch = np.full((32, 9, 3), 60000, dtype=np.uint16)
    patch[8:22] = 1000
    patch[22:] = 8000
    return patch


def _contact(patch, increasing=False, *, column=None, limit=1_000_000, planes=PLANES):
    budget = NativeCompartmentBudget("source", "lane", available_value_visits=limit,
                                    persistent_input_bytes=0, maximum_temporary_bytes=1_000_000)
    column = patch[:, 4] if column is None else column
    return terminal_rim_contact(column, patch, 0, (8,), REFS, planes, PLAN, increasing, FLOOR, budget)


class GuardedTerminalHeightTests(unittest.TestCase):
    def test_complete_spectral_range_is_preserved_and_both_directions_agree(self):
        patch = _patch()
        top, limited = _contact(patch)
        bottom, _ = _contact(patch, True)
        self.assertFalse(limited)
        self.assertEqual(top.material_run, (8, 22))
        self.assertEqual(top.position_px.minimum, 20)
        self.assertEqual(top.position_px.maximum, 22)
        self.assertEqual(top.position_px.minimum + bottom.position_px.maximum, 199)
        self.assertEqual(top.position_px.maximum + bottom.position_px.minimum, 199)

    def test_two_scales_and_two_window_lengths_match_literal_measurement(self):
        rng = np.random.default_rng(318)
        patch = _patch().astype(np.int32)
        patch[8:] += rng.integers(-400, 400, size=patch[8:].shape)
        profiles = tuple(np.median(patch[:, 4-r:5+r], axis=1) for r, _ in REFS)
        ray = patch[:, 4]
        actual, strengths, _ = _spectral_cuts(profiles, ray, REFS, 4, 2, FLOOR)
        expected = {}
        for at in range(4, len(ray)-4+1):
            values = tuple(spectral_face_contrast(p[at-4:at+4], 2, 4, h, 1)
                           for p, (_, h) in zip(profiles, REFS))
            if (None not in values and all((np.median(p[at:at+w], axis=0) < FLOOR).all()
                                          for p in (*profiles, ray) for w in (2, 4))):
                expected[at] = min(values)
        self.assertTrue(expected)
        self.assertEqual(dict(zip(actual.tolist(), strengths.tolist())), expected)

    def test_literal_departure_or_two_complete_profiles_still_need_the_raw_connection(self):
        patch = _patch()
        patch[22:, 4] = 1000
        self.assertIsNotNone(_contact(patch)[0])
        patch[12, :, 0] = 0
        self.assertIsNone(_contact(patch)[0])
        patch = _patch()
        patch[22:] = 1000
        self.assertIsNone(_contact(patch)[0])
        patch[22:] = 60000
        self.assertIsNone(_contact(patch)[0])

    def test_inconsistent_reread_insufficient_work_and_disjoint_cuts_have_no_height(self):
        patch = _patch()
        column = patch[:, 4].copy()
        column[0, 0] -= 1
        with self.assertRaisesRegex(ValueError, "original rail column"):
            _contact(patch, column=column)
        self.assertEqual(_contact(patch, limit=1), (None, True))
        patch[13:17] = 8000
        self.assertIsNone(_contact(patch)[0])

    def test_terminal_column_requires_same_uninterrupted_external_color(self):
        rgb = np.full((100, 3), 1000, dtype=np.uint16)
        rgb[:25] = 60000
        low = (60000,)*3
        join = Record(exterior_rgb_minimum=low, exterior_rgb_maximum=low)
        end = Record(rgb_minimum=low, rgb_maximum=low)
        self.assertEqual(_terminal_rail(rgb, join, end, KERNELS).outer_depths, (25, 25))
        rgb[3, 0] -= NATIVE_CODE + 1
        self.assertIsNone(_terminal_rail(rgb, join, end, KERNELS))

    def test_density_uses_measured_radius_and_never_fills_a_missing_pair(self):
        rays = tuple(Record(trace=t, top=Record(contact=True), bottom=Record(contact=True))
                     for t in (10, 30, 50, 70, 90))
        self.assertFalse(_supplement(rays, 5, 99, 5))
        rays[2].top.contact = None
        self.assertEqual(_supplement(rays, 5, 99, 5), (35, 40, 45, 55, 60, 65))
        rays[2].bottom.contact = None
        self.assertFalse(_supplement(rays, 5, 99, 5))
