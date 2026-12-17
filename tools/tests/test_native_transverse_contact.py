"""Measured contacts only exclude an incompatible binding on every original read."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_interior_pair import InteriorPairRead, _transverse_width
from x5crop.detection.photo_geometry.native_interior_pair_conflict import refute_interior_pair
from x5crop.detection.photo_geometry.native_transverse_contact import (
    connected_stock_rows, measure_transverse_contacts,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse as Use


def _work(limit=10**8):
    return NativeCompartmentBudget("scan", "lane", available_value_visits=limit,
        maximum_temporary_bytes=10**8, persistent_input_bytes=0)


class TransverseContactsTest(unittest.TestCase):
    def setUp(self):
        self.traces = tuple(range(30, 331, 50))
        self.query = Row(query_id="q", lane_id="lane", trace_positions_px=self.traces,
                         trace_axis_scale_px_per_mm=Span.exact(86.), boundary_axis_scale_px_per_mm=Span.exact(86.))
        self.template = Row(frame_width_px=Span(120., 300.), count=4, direction=1)
        self.rows = np.full((len(self.traces), 160, 3), 1000.)
        self.rows[:, 20:60] = self.rows[:, 100:140] = 20000.
        self.image = np.repeat(self.rows[0].astype(np.uint16), 5, axis=0)[:, None, :].repeat(361, axis=1)
        self.chains = tuple(tuple(Row(cell=Box(x, y, x+10, y+10)) for y in (10, 175, 575, 750))
                            for x in (75, 225))

    def read(self, saved=None, *, limit=10**8):
        return measure_transverse_contacts(self.image if saved is None else None, self.rows, 0, (0, 80, 160),
            self.query, self.template, 5, 180., np.array([[1., 0., 0., -1100.]]), np.full(3, 60000.),
            _work(limit), saved)

    def test_two_paths_all_traces_and_four_separate_contacts_are_replayed(self):
        proof = self.read()
        self.assertEqual([c.sites[0] for c in proof.contacts], [(100,), (300,), (500,), (700,)])
        self.assertEqual(self.read(proof), proof)
        self.assertIsNone(self.read(limit=1))
        with self.assertRaises(ValueError):
            self.read(replace(proof, broad_medians_hex=proof.broad_medians_hex[:-24]))
        with self.assertRaises(ValueError):
            replace(proof, contacts=proof.contacts[:3])
        self.rows[1:, 40] = 1000.
        self.assertIsNone(self.read())

    def test_one_scale_or_one_channel_cannot_identify_a_face(self):
        self.image[100:130, :52] = 1000
        self.assertFalse(self.read().contacts)
        self.assertIsNone(self.read(limit=1))
        self.image[100:130, :52] = 20000
        self.image[100:300, :, 1:] = 1000
        self.assertFalse(self.read().contacts)

    def test_patched_or_partial_stock_columns_cannot_substitute_for_the_component(self):
        wall = Row(first=0, material=np.ones((90, 361), bool), original_stock_columns=(0, 361))
        def connected(limit=10**8):
            return connected_stock_rows(wall, self.traces, 5, 11, 21, 9, _work(limit))
        self.assertTrue(connected())
        self.assertFalse(connected(1))
        wall.original_stock_columns = (10, 361)
        self.assertFalse(connected())
        wall.original_stock_columns = (0, 361)
        wall.material[:5, 25:37] = False
        self.assertFalse(connected())

    def test_one_compatible_raw_site_or_stage_keeps_the_whole_interpretation(self):
        reading = self.read()
        faces, width = _transverse_width(reading, 2, self.chains, (0, 80, 160), self.query, self.template, "scan")
        pair = InteriorPairRead(2, "", faces, width, transverse=reading)
        roles = Row(compartments=(Row(original_trace_bounds=tuple((t, None) for t in self.traces)),)*4)
        divider = Row(direction=1, roles=roles, source_shape=(800, 361), connected_optical=Row(interior_pair=pair))
        key, first, last = Id("edge"), Id("p1"), Id("p2")
        span = Span(479., 481.)
        region = PhysicalLineRegion(180., ((479., 0.), (481., 0.)))
        edge = Row(measurement_basis=Basis.DIRECT_TRACE, observation_id=key, reference_trace_px=180.,
            sequence_connection_constraint=None, physical_line_region=region, transition_ids=(first, last),
            trace_coordinates_px=(30, 80), full_position_interval_px=span, effective_full_position_interval_px=span,
            position_protection_interval_px=span)
        line = Row(observation_id=key, physical_line_region=region, reference_trace_px=180.,
                   sequence_connection_constraint=None, physical_position_offset_px=Span.exact(0.))
        binding = Row(use=Use.PHASE_ANCHOR, observation_id=key, line_evidence=line, full_position_interval_px=span)
        roles.positions_by_transition = {first: (30, span), last: (80, span)}
        def fit(interval):
            return Row(template=self.template, role_bindings=(None,)*3+(binding,)+(None,)*4,
                       model_full_role_intervals_px=(interval,)*8)
        def check(*fits, limit=10**7):
            return refute_interior_pair(divider, fits, {key: edge}, 11, limit)
        conflict, cost = check(fit(span))
        self.assertEqual((conflict.role_index, conflict.observation_id), (3, key))
        self.assertIsNone(check(fit(span), limit=cost-1)[0])
        self.assertIsNone(check(fit(span), fit(Span(301., 484.)))[0])
        roles.positions_by_transition[first] = (30, Span(320., 481.))
        self.assertIsNone(check(fit(span))[0])
        del roles.positions_by_transition[first]
        self.assertIsNone(check(fit(span))[0])
