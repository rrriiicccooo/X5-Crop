from types import SimpleNamespace as Row
import unittest

from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_wall_continuation import _continuous_witness, _registered_peaks


class WallContinuationTests(unittest.TestCase):
    def setUp(self):
        self.line = PhysicalLineRegion(0., ((10., .5), (11., .5)))
        self.traces = (0, 2, 4)
        self.points = tuple(Row(query_id="one", transition_id=t, trace_coordinate_px=t, peak_source=True,
            polarity=-1, physical_position_interval_px=self.line.project(t)) for t in self.traces)

    def test_single_line_must_touch_real_runs_including_the_missing_rows(self):
        cuts = {0: (9, 10, 11, 12), 2: (11, 12, 13)}
        self.assertTrue(_continuous_witness(self.line, self.points, cuts))
        for bad in ((), (12,), (9, 10, 14, 15), (16, 17)):
            self.assertFalse(_continuous_witness(self.line, self.points, {**cuts, 2: bad}))
        veto = Row(trace_coordinate_px=4, physical_position_interval_px=FiniteInterval(15., 18.))
        self.assertFalse(_continuous_witness(self.line, self.points[:2]+(veto,), cuts))

    def test_original_query_polarity_and_peak_identity_must_be_unique(self):
        edge = Row(physical_line_region=self.line, polarity=-1, transition_ids=(2, 4), trace_coordinates_px=(2, 4))
        peer = Row(polarity=1, transition_ids=(9,), trace_coordinates_px=(4,))
        raw = {p.transition_id: p for p in self.points}
        raw[9] = Row(query_id="one", polarity=1, trace_coordinate_px=4, peak_source=True)

        def check(points):
            m = Row(query=Row(query_id="one", trace_positions_px=self.traces), transitions=points)
            return _registered_peaks(edge, peer, raw, (m,), self.traces)

        self.assertEqual(check(self.points), self.points)
        for points in (self.points[1:], self.points+self.points[:1], self.points[::-1]+self.points):
            self.assertFalse(check(points))
        for attr, value in (("query_id", "two"), ("polarity", 1), ("peak_source", None)):
            other = Row(**{**vars(self.points[0]), attr: value})
            self.assertFalse(check((other, *self.points[1:])))
        raw[9].query_id = "two"
        self.assertFalse(check(self.points))
