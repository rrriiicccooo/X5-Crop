"""A short exposure needs original scan coverage and independent physical facts."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_regional_stripe import _wall_contacts, _raw_link
from x5crop.detection.photo_geometry.native_short_end import ShortEndDomain
from x5crop.detection.photo_geometry.native_terminal_cross import _screen, _contacts, TransverseStrip
from x5crop.detection.photo_geometry.template_frame_width import DirectFrameWidthObservation, NativeCompartmentWidthEvidence
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse
from x5crop.detection.photo_geometry.template_short_end_output import ShortEndProtection


class RegionalStockTest(unittest.TestCase):
    def test_wall_for_both_directions_requires_unbroken_stock_and_three_channels(self):
        rows = np.full((3, 24, 3), 2000., dtype=float)
        rows[:, :12] = 35000.
        planes = np.array([[1., 0., 0., -5000.]])

        def contacts(direction):
            return _wall_contacts(rows, (2, 10, 18), 50, direction*2, 2, 4, planes)
        for direction in (-1, 1):
            result = contacts(direction)
            self.assertEqual(len(result), 3)
            self.assertTrue(all(cut == 50 and span.contains(49.5) for _, cut, span in result))
        rows[0, 13] = 35000.
        self.assertFalse(contacts(1))
        rows[0, 13] = 2000.
        rows[2, :12, 2] = 2000.
        self.assertEqual(tuple(t for t, _, _ in contacts(1)), (2, 10))
        rows[:, 10:12] = 2000.
        self.assertFalse(contacts(1))

    def test_new_region_cannot_borrow_a_peak_or_choose_between_two_parents(self):
        line = Row(reference_trace_px=10., vertices=((48., 0.), (52., 0.), (50., .01)))
        contacts = tuple((t, 50, Span(48., 52.)) for t in (2, 10, 18))
        ids = tuple(ObservationId(f"transition:{i}") for i in range(4))
        edge = Row(transition_ids=ids[:2], raw_evidence_group_id=None, native_broad_supports=(),
                   added_regional_tone_role=None, aggregate_support_id=None, native_terminal_interface_id=None,
                   physical_line_region=line, polarity=-1)
        raw = {i: Row(transition_id=i, query_id="q", trace_coordinate_px=t, gradient_z=5., polarity=-1,
                      left_tone_mean=60., right_tone_mean=20., physical_position_interval_px=Span(49., 51.),
                      canonical_coordinate_px=50.) for i, t in zip(ids[:3], (2, 10, 18), strict=True)}
        self.assertEqual(_raw_link(edge, contacts, raw, 1, 6), ids[:3])
        self.assertFalse(_raw_link(edge, contacts, raw, 1, 2))
        last = raw[ids[2]]
        raw[ids[3]] = Row(**{**vars(last), "transition_id": ids[3]})
        self.assertFalse(_raw_link(edge, contacts, raw, 1, 6))
        del raw[ids[3]]
        last.query_id = "other"
        self.assertFalse(_raw_link(edge, contacts, raw, 1, 6))
        last.query_id = "q"
        last.physical_position_interval_px = Span(58., 60.)
        self.assertFalse(_raw_link(edge, contacts, raw, 1, 6))

    def test_three_connected_tiles_need_structure_and_the_same_stock_run(self):
        data = np.full((27, 27, 3), 2000, dtype="<u2")
        # Each tile needs gradients in two directions. A symmetric highlight
        # gives equal support on the two axes without stochastic texture.
        y, x = np.indices((9, 9)) - 4
        data[:, :9] = np.tile(50000 - 1000*(x*x + y*y), (3, 1))[:, :, None]
        scanner = np.full(3, 63000)
        stock = np.full(3, 6000)
        planes = np.array([[1., 0., 0., -5000.]])

        def read(high):
            candidates = tuple(_screen(data, 9, 9, 6, 12, planes, stock, scanner))
            raw = data if high else data[:, ::-1]
            strip = TransverseStrip(2, 13, high, Box(0, 0, 27, 27), raw.tobytes().hex())
            return _contacts(strip, candidates, 9, 6, stock, scanner, planes)

        for high in (False, True):
            self.assertEqual(tuple(c.trace for c in read(high)), (4, 22))
        data[15, 17] = 65535
        self.assertFalse(read(True))
        data[15, 17] = 2000
        data[9:18, 9:] = 19000
        self.assertFalse(read(True))
        data[9:18, 9:] = 2000
        data[9:18, :9] = 19000
        self.assertFalse(read(False))


class ShortEndContractTest(unittest.TestCase):
    def setUp(self):
        self.parts = (Span(-.5, 60.), Span(65., 170.), Span(175., 280.), Span(285., 390.), Span(395., 519.5))
        ids = tuple(map(ObservationId, ('a', 'b', 'c', 'd')))
        pairs = tuple(DirectFrameWidthObservation(a, b, a, b, Span(98., 102.))
                      for a, b in zip(ids[::2], ids[1::2], strict=True))
        width = NativeCompartmentWidthEvidence('source', 'lane', ids, pairs)
        self.domain = ShortEndDomain('source', 'lane', (520, 100), BoundaryAxis.X, 1, 5, False, ids[0],
            self.parts[0], Span(5., 96.), self.parts, ((56, 68), (169, 177), (278, 290), (388, 397)),
            (Span(66., 68.), Span(166., 168.), Span(286., 288.), Span(386., 388.)), width)
        source = Row(native_ordinal_roles=None, source_extent=Row(width=520, height=100), lane_id='lane',
                     sampling_authority_box=Box(0, 0, 520, 100), width_axis=BoundaryAxis.X, terminal_padding=())
        failure = Row(role_index=0, source_terminal_clipped=True, observation_id=None)
        self.admission = Row(source_domain=source, original_holder_admitted=False, current_holder_admitted=False,
            original_source_domain_admitted=True, current_source_domain_admitted=True, holder_span_px=Span(0., 519.),
            original_holder_violations=(failure,), current_holder_violations=(failure,),
            original_source_terminal_role_indices=(0,), current_source_terminal_role_indices=(0,))
        self.fit = Row(template=Row(direction=1, count=5, frame_width_px=Span(97., 103.)),
                       model_full_role_intervals_px=[Span(-48., -40.)]+[None]*9,
                       role_bindings=[None, self.binding(ids[0], 52.), *([None]*7), self.binding(ids[3], 500.)])

    @staticmethod
    def binding(key, position):
        region = Row(vertices=((position, 0.),), project=lambda t: Span(position-1., position+1.))
        line = Row(observation_id=key, physical_line_region=region, physical_position_offset_px=Span(-1., 1.),
                   sequence_connection_constraint=None)
        return Row(use=SequenceBindingUse.PHASE_ANCHOR, observation_id=key, line_evidence=line,
                   full_position_interval_px=Span(position-1., position+1.))

    def proof(self, *earlier):
        return ShortEndProtection.build(self.domain, self.admission, (*earlier, self.fit))

    def test_only_the_unbound_off_scan_terminal_may_fail_both_holder_checks(self):
        self.assertIsNotNone(self.proof())
        self.admission.original_holder_violations[0].observation_id = 'peak'
        self.assertIsNone(self.proof())
        self.admission.original_holder_violations[0].observation_id = None
        self.admission.current_source_domain_admitted = False
        self.assertIsNone(self.proof())
        self.admission.current_source_domain_admitted = True
        self.fit.model_full_role_intervals_px[0] = Span(-48., -.5)
        self.assertIsNone(self.proof())
        self.fit.model_full_role_intervals_px[0] = Span(-48., -40.)
        self.fit.role_bindings[0] = self.binding('end', -44.)
        self.assertIsNone(self.proof())

    def test_visible_window_must_include_both_corners_and_previous_native_roles(self):
        def output(span):
            return Row(lane_id='lane', sequence_direction=1, width_axis=BoundaryAxis.X, required_source_footprint=tuple(
                (x, y) for x in (span.minimum, span.maximum) for y in (5., 96.)))
        windows = tuple(map(output, self.parts))
        proof = self.proof()
        self.assertTrue(proof.covers(windows))
        earlier = Row(**{**vars(self.fit), 'role_bindings': list(self.fit.role_bindings)})
        earlier.role_bindings[4] = self.binding('older', 175.)
        self.assertFalse(self.proof(earlier).covers(windows))
        self.assertFalse(proof.covers((output(Span(0., 60.)), *windows[1:])))
        windows[0].required_source_footprint = windows[0].required_source_footprint[:-1]
        self.assertFalse(proof.covers(windows))
        with self.assertRaises(ValueError):
            replace(self.domain, width_positions=self.domain.width_positions[::-1])
        with self.assertRaises(ValueError):
            replace(proof, spans=proof.spans[1:])
