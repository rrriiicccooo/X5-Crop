"""One-sided scanner contact needs native signs, connected stock and positive independent scenes."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_raster_scene_neighborhood import _windows, supplement_raster_scenes
from x5crop.detection.photo_geometry.native_signed_stripe_plan import signed_stripe_plan
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis


def budget(visits=10**8):
    return NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                  persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class SignedStripePlanTest(unittest.TestCase):
    def setUp(self):
        self.runs = ((121, 151), (190, 210), (274, 354), (453, 483))
        self.template = Record(frame_width_px=FiniteInterval(100., 150.),
                               frame_height_px=FiniteInterval(183., 195.), count=4)
        self.raw = {}
        self.edges = []
        for i, a in enumerate((121, 274, 453)):
            key = ObservationId(f"e:{i}")
            interval = FiniteInterval(a-2., a+2.)
            self.raw[key] = Record(transition_id=key, polarity=-1, physical_position_interval_px=interval)
            self.edges.append(Record(observation_id=key, polarity=-1, physical_line_region=True,
                measurement_basis=Basis.DIRECT_TRACE, effective_full_position_interval_px=interval,
                transition_ids=(key,)))

    def plan(self, work=None, transverse=200):
        return signed_stripe_plan(self.runs, self.edges[::2], self.edges, self.raw, self.template,
                                  (600, transverse), ((10, 130, 137),), 60., 8, work or budget())

    def test_schedule_retains_unused_dark_run_and_measures_beyond_borrowed_center(self):
        plan = self.plan()
        self.assertEqual(plan.runs, self.runs)
        self.assertEqual(plan.signed_parents[1], ())
        self.assertEqual(plan.probes, ((121, 151), (274, 304), (453, 483)))
        self.assertEqual(plan.contact_cores(((124, 147), (282, 296), (456, 480)), 8, 3),
                         ((124, 147), (277, 301), (456, 480)))
        with self.assertRaises(ValueError):
            replace(plan, signed_parents=plan.signed_parents[:-1])
        with self.assertRaises(ValueError):
            replace(plan, probes=(plan.probes[0], (271, 300), plan.probes[2]))
        with self.assertRaises(ValueError):
            replace(plan, signed_parents=(*plan.signed_parents[:-1], plan.signed_parents[0]))

    def test_darkness_missing_raw_peak_wrong_polarity_or_unpaid_search_never_qualifies(self):
        self.assertIsNone(self.plan(budget(0)))
        self.assertIsNone(self.plan(transverse=210))
        edge = self.edges[1]
        edge.physical_line_region = None
        self.assertIsNone(self.plan())
        edge.physical_line_region = True
        peak = self.raw[edge.observation_id]
        peak.polarity = 1
        self.assertIsNone(self.plan())
        peak.polarity = -1
        peak.physical_position_interval_px = FiniteInterval(244., 247.)
        self.assertIsNone(self.plan())
        self.raw.pop(edge.observation_id)
        self.assertIsNone(self.plan())


class OriginalSceneSearchTest(unittest.TestCase):
    def setUp(self):
        self.stock = np.array([1500]*3)
        self.scanner = np.array([62000]*3)
        self.planes = (np.array([[1., 0., 0., -1200.], [0., 1., 0., -1200.], [0., 0., 1., -1200.]]),)*3
        self.query = Record(trace_positions_px=(20, 66, 112, 158, 204, 250),
                            boundary_axis_scale_px_per_mm=FiniteInterval.exact(80.))
        self.rgb = np.zeros((260, 270, 3), dtype=np.uint16)
        self.cells = tuple((ObservationId(f"parent:{i}"), Box(53, t, 72, t+19))
                           for i, t in enumerate((50, 150)))
        self.inventory = Record(geometry=Record(compartments=(Record(ordinal=1, witness_indices=(0, 1)),)),
                                original_medians=())
        self.rays = tuple(GuardedSceneRay(1, t, ObservationId(f"prior:{i}"), Box(t-9, 119, t+10, 138),
                          i, "aa", True) for i, t in ((1, 135), (2, 217)))
        self.rgb[120:192, 31:94] = np.random.default_rng(3).integers(4000, 50000, (72, 63, 3), dtype=np.uint16)

    def read(self, work, replay=None, reach=250., rays=None):
        return supplement_raster_scenes(self.rgb if replay is None else None, self.rgb.shape[:2], self.query,
            self.inventory, self.cells, (FiniteInterval(0., 260.),), reach, 350., self.rays if rays is None else rays,
            self.planes, self.stock, self.scanner, work, 4096, replay)

    def test_failed_windows_are_paid_and_replayed_before_the_unique_positive_cell(self):
        work = budget()
        records, extra = self.read(work)
        self.assertEqual(len(records), 2)
        self.assertIsNone(records[0].selected)
        self.assertEqual(len(extra), 1)
        ray, = extra
        self.assertEqual((ray.region, ray.cell), (0, records[1].selected))
        self.assertEqual(ray.scene_parent_id, records[1].selected_id)
        self.assertNotIn(ray.scene_parent_id, {k for k, _ in self.cells})
        self.assertTrue(ray.cell.left <= ray.trace < ray.cell.right)
        replay = budget()
        self.assertEqual(self.read(replay, records), (records, extra))
        self.assertEqual(work.steps, replay.steps)
        with self.assertRaises(ValueError):
            self.read(budget(), records[:-1])
        self.assertEqual(self.read(budget(0)), ((), ()))
        self.assertFalse(self.read(budget(), reach=100.)[1])
        self.assertEqual(self.read(budget(), rays=(*self.rays, ray)), ((), ()))

    def test_constant_bright_patch_fails_and_original_inventory_must_agree(self):
        self.rgb[:] = 20000
        self.assertFalse(self.read(budget())[1])
        key, box = self.cells[0]
        self.inventory.original_medians = ((box, key, (0., 0., 0.)),)
        with self.assertRaisesRegex(ValueError, "registered cell"):
            self.read(budget())

    def test_integral_filter_checks_every_pixel_even_at_the_far_corner(self):
        data = self.rgb[120:151, 40:77].copy()
        data[3, 5] = 0
        data[-1, -1, 2] = self.scanner[2]
        actual = _windows(data, 9, 11, 2, self.stock, self.scanner)
        expected = []
        for i in range(0, 23, 2):
            for j in range(0, 27, 2):
                patch = data[i:i+9, j:j+11]
                if np.all(np.any(patch > self.stock, axis=2)) and np.all(patch < self.scanner):
                    expected.append((i, j))
        np.testing.assert_array_equal(actual, expected)
