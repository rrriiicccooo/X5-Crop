"""Independent physical size measurements at the two complete non-spare-side photos."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_separated_width import measure_separated_width
from x5crop.detection.photo_geometry.native_separated_rim import measure_separated_rim
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis


def budget(available=10**9):
    return NativeCompartmentBudget("input", "lane", available_value_visits=available,
                                   persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class SeparatedWidthContractTest(unittest.TestCase):
    def setUp(self):
        self.traces = (9, 18, 27, 36, 45, 54)
        self.rows = np.full((len(self.traces), 344, 3), 20000.)
        self.stock = np.zeros(self.rows.shape[:2], dtype=bool)
        self.edges, self.points = [], {}
        for a, b in ((16, 32), (110, 126), (204, 220), (298, 320)):
            self.rows[:, a:b] = 1500.
            self.stock[:, a:b] = True
        for i, cut in enumerate((32, 110, 126, 204, 220, 298)):
            position = cut*2-.5
            span = Span(position-1., position+1.)
            sign = 1 if i%2 == 0 else -1
            peaks = tuple(ObservationId(f'peak:{cut}:{t}') for t in self.traces)
            for key, t in zip(peaks, self.traces, strict=True):
                self.points[key] = Row(query_id="trace", polarity=sign, transition_id=key, trace_coordinate_px=t,
                    left_tone_mean=40., right_tone_mean=40.+10*sign, gradient_z=6., tone_z=8.,
                    canonical_coordinate_px=position, localization_interval_px=span, physical_position_interval_px=span)
            self.edges.append(Row(observation_id=ObservationId(f"edge:{cut}"), trace_coordinates_px=self.traces,
                polarity=sign, transition_ids=peaks, evidence_state=BoundaryEvidenceState.SUPPORT,
                measurement_basis=Basis.DIRECT_TRACE, raw_evidence_group_id=None, added_regional_tone_role=None,
                native_broad_supports=(), native_terminal_interface_id=None, sequence_connection_constraint=None,
                aggregate_support_id=None, full_position_interval_px=span, effective_full_position_interval_px=span,
                position_protection_interval_px=None,
                physical_line_region=Row(vertices=((position, 0.),), reference_trace_px=31.5)))
        self.walls = tuple(Row(plan=Row(core_interval=(k*2+4, k*2+12)),
            original_face_pairs=((self.edges[j].observation_id, self.edges[j+1].observation_id),))
            for j, k in ((1, 110), (3, 204)))

    def measure(self, *, high=True, available=10**9, direction=1):
        link = Row(high=high, probes=(1, 2, 3), before=Row(edge_id=self.edges[3].observation_id),
                   after=Row(edge_id=self.edges[2].observation_id))
        template = Row(direction=direction, count=3, frame_width_px=Span(145., 170.))
        return measure_separated_width(self.rows, self.stock, self.walls, link, self.traces,
            (2, 2, 2, 4, 18), tuple(self.edges), self.points, self.points, Row(lane_id="lane"),
            template, budget(available), 0)

    def test_cut_end_determines_calibration_pair_before_measuring(self):
        measured = self.measure()
        self.assertEqual(measured.first_ordinal, 1)
        self.assertEqual(measured.evidence.separator_material_ids, tuple(e.observation_id for e in self.edges[:4]))
        rev = self.measure(high=False, direction=-1)
        self.assertEqual(rev.first_ordinal, 2)
        self.assertEqual(rev.evidence.pairs[0].start_observation_id, self.edges[3].observation_id)
        self.assertIsNone(self.measure(available=0))
        with self.assertRaises(ValueError):
            replace(measured, contacts=measured.contacts[:-1])

    def test_extra_dark_band_missing_query_and_displaced_wall_do_not_grant_width(self):
        self.rows[:, 52:62] = 1000.
        self.stock[:, 52:62] = True
        self.assertIsNone(self.measure())
        self.stock[:, 52:62] = False
        self.rows[:, 52:62] = 20000.
        self.walls[0].plan.core_interval = (80, 90)
        self.assertIsNone(self.measure())
        self.walls[0].plan.core_interval = (224, 232)
        self.points.pop(self.edges[2].transition_ids[0])
        self.assertIsNone(self.measure())

    def test_ambiguous_line_or_inconsistent_original_polarity_is_preserved(self):
        self.edges.append(self.edges[0])
        self.assertIsNone(self.measure())
        self.edges.pop()
        self.points[self.edges[0].transition_ids[-1]].polarity = -1
        self.assertIsNone(self.measure())

    def test_internal_film_color_change_does_not_establish_photo_width(self):
        self.stock[:2, 32:36] = True
        self.assertIsNone(self.measure())


class SeparatedRimContractTest(unittest.TestCase):
    def setUp(self):
        self.exterior = (64500, 64800, 64900)
        self.pixels = np.full((1200, 800, 3), self.exterior, dtype=np.uint16)
        self.pixels[:, 80:720] = 2000
        self.pixels[:, 120:680] = 24000
        self.pixels[600:, 120:680] = self.exterior
        self.origins = tuple(range(50, 1200, 50))
        self.width = Row(first_ordinal=1, positions=tuple(Span(x-2., x+2.) for x in (30, 540, 660, 1170)))
        self.planes = (np.array([[1., 0., 0., -4000.]]),)*3

    def measure(self, saved=None, available=10**9):
        query = Row(query_id="scan", trace_axis_scale_px_per_mm=Span.exact(74.))
        return measure_separated_rim(None if saved else self.pixels, self.pixels.shape[:2], self.width, query,
            Row(frame_height_px=Span(505., 615.)), self.origins, self.exterior, self.planes, budget(available), 0, saved)

    def test_literal_exterior_stock_and_two_signed_contacts_are_distinct(self):
        measurement = self.measure()
        self.assertEqual(len(measurement.attempts), 2)
        self.assertTrue(measurement.measured_height_px.contains(560.))
        self.assertIsNone(measurement.attempts[1].measured_height_px)
        self.assertEqual(self.measure(measurement), measurement)
        self.assertIsNone(self.measure(available=0))
        with self.assertRaises(ValueError):
            self.measure(replace(measurement, attempts=measurement.attempts[1:]))

    def test_same_color_as_exterior_or_no_stock_gap_withholds_size(self):
        self.pixels[:, 120:680] = self.exterior
        self.assertIsNone(self.measure().measured_height_px)
        self.pixels[:, 80:720] = 18000
        self.assertIsNone(self.measure().measured_height_px)

    def test_second_matching_height_does_not_erase_the_first_or_permit_conflict(self):
        initial = self.measure()
        self.pixels[600:, 120:680] = 24000
        matching = self.measure()
        self.assertEqual(initial.measured_height_px, matching.measured_height_px)
        self.assertEqual(initial.observation_ids, matching.observation_ids)
        self.assertTrue(all(a.measured_height_px for a in matching.attempts))
        self.pixels[600:, 120:144] = 2000
        conflicting = self.measure()
        self.assertTrue(all(a.measured_height_px for a in conflicting.attempts))
        self.assertIsNone(conflicting.measured_height_px)
