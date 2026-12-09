import unittest

from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.template_raster_axis_coverage import raster_long_window_starts


class RasterAxisCoverageContractTest(unittest.TestCase):
    def test_full_width_window_reserves_one_pixel_cell_cut_for_both_neighbors(self):
        spans = (FiniteInterval(1.0, 40.0), FiniteInterval(68.0, 80.0))
        self.assertEqual(
            raster_long_window_starts(spans, requested_width=60.0, source_length=145),
            (FiniteInterval.exact(-0.5), FiniteInterval(59.5, 68.0)),
        )

    def test_subpixel_gap_without_a_complete_pixel_cell_cannot_split_the_raster(self):
        spans = (FiniteInterval(20.0, 60.6), FiniteInterval(61.4, 90.0))
        self.assertIsNone(raster_long_window_starts(spans, requested_width=55.0, source_length=140))

    def test_fitting_each_slot_without_the_other_does_not_prove_a_joint_output(self):
        spans = (FiniteInterval(16.0, 39.0), FiniteInterval(44.0, 72.0))
        self.assertIsNone(raster_long_window_starts(spans, requested_width=50.0, source_length=100))
