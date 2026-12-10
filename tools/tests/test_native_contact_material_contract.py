"""Exercise original native windows and the independent contact witnesses."""

from dataclasses import replace
import unittest

import numpy as np

from x5crop.domain import ObservationId
from x5crop.detection.photo_geometry.native_contact_material import (
    NativeContactTextureObservation,
    _validate_texture_read,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import (
    NativePhotoMaterialTextureWindow,
    _pack,
)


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


if __name__ == "__main__":
    unittest.main()
