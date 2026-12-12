"""Exercise original native windows and the independent contact witnesses."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_contact_material import (
    NativeContactDenseTextureObservation,
    NativeContactDenseTexturePlan,
    NativeContactTextureObservation,
    _dense_texture_windows,
    _observe_dense_texture,
    _validate_dense_texture_read,
    _validate_texture_read,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import (
    NativePhotoMaterialTextureWindow,
    _pack,
)
from x5crop.detection.photo_geometry.native_terminal_stock_faces import (
    _exterior_trace_ranges,
    terminal_exterior_traces_confirmed,
)
from x5crop.detection.photo_geometry.robust_line_fit import physical_line_region


class NativeContactMaterialTest(unittest.TestCase):
    def setUp(self):
        stride = 15
        feature = np.zeros((45, 3 * stride - 4), dtype=bool)
        feature[:, stride] = True
        window_a = NativePhotoMaterialTextureWindow(ObservationId("raw:a"), 50, 65, 100, 145, stride)
        window_b = NativePhotoMaterialTextureWindow(ObservationId("raw:b"), 150, 165, 100, 145, stride)
        self.first = NativeContactTextureObservation(
            window_a.raw_id, "original-query", 0, window_a, 1, 2.0, _pack(feature),
            ((255.0, 0.5),) * 3,
        )
        self.second = NativeContactTextureObservation(
            window_b.raw_id, "original-query", 2, window_b, -1, 2.0, _pack(feature), (),
        )
        self.plan = (("original-query", ((0, window_a),)), ("original-query", ((2, window_b),)))
        self.feature = feature

    def test_complete_crossings_must_retain_independent_original_queries(self):
        _validate_texture_read((self.first, self.second), self.plan)
        with self.assertRaisesRegex(ValueError, "original full raw window"):
            _validate_texture_read((replace(self.first, query_id="new-query"), self.second), self.plan)
        with self.assertRaisesRegex(ValueError, "independent native texture regions"):
            _validate_texture_read((self.first, replace(self.second, region=self.first.region)), self.plan)
        with self.assertRaisesRegex(ValueError, "independent native texture regions"):
            _validate_texture_read((replace(self.first, cell_signals=()), self.second), self.plan)

    def test_disconnected_crossing_keeps_the_contact_eligible(self):
        self.feature[22, :] = False
        broken = replace(self.second, connected_feature_hex=_pack(self.feature))
        with self.assertRaisesRegex(ValueError, "measured same-sign crossing"):
            _validate_texture_read((self.first, broken), self.plan)


class DenseContactMaterialTest(unittest.TestCase):
    def setUp(self):
        self.traces = tuple(range(30, 231, 20))
        identity = ObservationId("registered-line")
        physical = physical_line_region(((30, FiniteInterval(99, 101)), (230, FiniteInterval(99, 101))),
                                        .05, 130)
        self.edge = SimpleNamespace(physical_line_region=physical)
        self.plan = NativeContactDenseTexturePlan(identity, "original-query", (30, 231), (75, 125),
                                                 8, 6, len(physical.vertices))

    def test_dense_observations_replay_in_original_regions(self):
        expected = {}
        for region, window in _dense_texture_windows(self.plan, self.edge, self.traces):
            expected.setdefault(region, window)
        observations = []
        for region in (0, 2):
            window = expected[region]
            height = window.normal_stop - window.normal_start
            feature = np.zeros((height, 3 * self.plan.trace_step - 4), dtype=bool)
            feature[:, self.plan.trace_step] = True
            observations.append(NativeContactDenseTextureObservation(region, window, 1, 2.0,
                _pack(feature), ((7.0, .3),) * (height // window.normal_step)))
        first, second = observations
        _validate_dense_texture_read((first, second), self.plan, self.edge, self.traces)
        wrong = replace(second.window, normal_start=second.window.normal_start + 1,
                        normal_stop=second.window.normal_stop + 1)
        with self.assertRaisesRegex(ValueError, "complete registered line"):
            _validate_dense_texture_read((first, replace(second, window=wrong)),
                                         self.plan, self.edge, self.traces)

    def test_actual_separator_breaks_dense_texture_even_with_photo_content(self):
        pixels = np.full((170, 260, 3), 2000, dtype=np.uint16)
        random = np.random.default_rng(42)
        pixels[:, 23:238] = random.integers(15000, 63000, (170, 215, 3), dtype=np.uint16)
        pixels[94:107] = 2000
        self.assertEqual(_observe_dense_texture(pixels, self.plan, self.edge, self.traces), ())


class TerminalStockExteriorTest(unittest.TestCase):
    def test_only_missing_traces_at_the_transverse_edges_can_belong_to_exterior(self):
        traces = (2, 5, 8, 11, 14)
        self.assertEqual(_exterior_trace_ranges(traces, (5, 8, 11), 16), ((0, 3), (14, 16)))
        self.assertIsNone(_exterior_trace_ranges(traces, (2, 5, 11, 14), 16))

    def test_exterior_measurement_must_match_each_original_ray_exactly(self):
        plan = SimpleNamespace(increasing=True, exterior_trace_ranges=((0, 3),))
        color = (60000, 61000, 62000)
        profiles = np.tile(np.array(color, dtype=np.uint16), (3, 2, 1))
        self.assertTrue(terminal_exterior_traces_confirmed(plan, profiles, ((color, color),)))
        self.assertFalse(terminal_exterior_traces_confirmed(plan, profiles, ((color, (60000, 61000, 62001)),)))
        profiles[1, -1, 0] -= 1
        self.assertFalse(terminal_exterior_traces_confirmed(plan, profiles, ((color, color),)))


if __name__ == "__main__":
    unittest.main()
