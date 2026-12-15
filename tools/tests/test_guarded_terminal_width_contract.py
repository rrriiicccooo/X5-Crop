"""A curved leader and an actual emulsion end can delimit two independent native photos."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from tools.regression.guarded_raster_ordinal_validation import _verify_exterior_rays
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_aperture_terminals import TerminalReadPlan
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_guarded_exterior import (
    GuardedExteriorRead, GuardedMeasuredTerminalFront, GuardedSourceExterior,
)
from x5crop.detection.photo_geometry.native_guarded_terminal_width import measure_guarded_terminal_width
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis


class GuardedTerminalWidthTest(unittest.TestCase):
    def setUp(self):
        self.traces = tuple(range(1, 10))
        self.query = Row(trace_positions_px=self.traces, boundary_axis_scale_px_per_mm=FiniteInterval.exact(20))
        self.edges, self.points = {}, {}

        def edge(name, base, sign):
            key = ObservationId(name)
            interval = FiniteInterval(base-1, base+1)
            ids = tuple(ObservationId(f'{name}-{trace}') for trace in self.traces)
            self.edges[key] = Row(observation_id=key, polarity=sign, transition_ids=ids, raw_evidence_group_id=None,
                measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE, effective_full_position_interval_px=interval)
            self.points.update((pid, Row(polarity=sign, trace_coordinate_px=x, physical_position_interval_px=interval))
                               for pid, x in zip(ids, self.traces, strict=True))
            return key

        head, end = edge('head', 20, 1), edge('end', 120, -1)
        start, tail = edge('start', 240, 1), edge('tail', 340, -1)
        self.outer = edge('scan', 374, 1)
        self.pixels = np.full((390, 11, 3), 500, dtype='<u2')
        self.pixels[:340] = 12000
        self.pixels[374:] = 65535
        exterior = GuardedSourceExterior('source', 'query', True, (65535,)*3, (65535,)*3)
        read = GuardedExteriorRead(self.pixels[300:, self.traces].tobytes().hex(), (self.outer,), (374,)*9)
        self.front = GuardedMeasuredTerminalFront(TerminalReadPlan(True, (300, 390), 2), exterior,
            tuple((x, 375) for x in self.traces), '', read)
        self.band = Row(left_edge_observation_id=tail, right_edge_observation_id=self.outer,
            observation_id=ObservationId('dark-band'), gap_interval_px=FiniteInterval(32, 36),
            transition_ids=self.edges[tail].transition_ids + self.edges[self.outer].transition_ids,
            measurement_basis=SeparatorBandMeasurementBasis.DIRECT_TRACE)

        def face(index, key):
            samples = tuple(Row(trace=x, source_transition_ids=(item,))
                            for x, item in zip(self.traces, self.edges[key].transition_ids, strict=True))
            return (Row(role_index=lambda count, direction: index, original_edge_id=key),
                    Row(original_edge_id=key, material_edge_id=key,
                        material_group_id=ObservationId(f'wall-{index}'), samples=samples))

        self.first, self.last = face(1, end), face(4, start)
        roles = Row(plans=(self.first[0], self.last[0]), connected_faces=(self.first, self.last),
                    roles=lambda count, direction: {(1, end), (4, start)})
        contacts = tuple((x, FiniteInterval(19, 21)) for x in self.traces)
        self.guarded = Row(source_id='source', lane_id='lane', direction=1, divider_reads=(1, 2),
            partition=Row(compartments=(1, 2, 3)), face_read=roles, width_evidence=None,
            leading_aperture=Row(read=Row(source_column_intervals=contacts)),
            measured_leader=Row(frames=(Row(start=FiniteInterval(16, 23)),)), terminal_reads=(None, Row(front=self.front)),
            stock_reference=Row(radius_px=0, planes=((1., 0., 0., -1000.),)))

    def measure(self, *, visits=10**8, bands=None):
        work = NativeCompartmentBudget('source', 'lane', available_value_visits=visits,
            persistent_input_bytes=0, maximum_temporary_bytes=10**7)
        return measure_guarded_terminal_width(self.guarded, self.query, self.edges, self.points,
            (self.band,) if bands is None else bands, FiniteInterval(90, 120), work)

    def test_full_curve_and_original_scene_side_not_scanner(self):
        first, last = self.measure().pairs
        self.assertEqual(first.width_px, FiniteInterval(96, 105))
        self.assertEqual(last.width_px, FiniteInterval(98, 102))
        self.assertEqual(last.end_observation_id, 'tail')
        self.assertIsNone(self.measure(bands=()))
        self.assertIsNone(self.measure(bands=(self.band, self.band)))
        self.assertIsNone(self.measure(visits=1))

    def test_unknowns_and_shared_material_cannot_supply_two_widths(self):
        self.last[1].samples[0].source_transition_ids = self.first[1].samples[0].source_transition_ids
        self.assertIsNone(self.measure())
        self.last[1].samples = self.last[1].samples[1:]
        self.assertIsNone(self.measure())

    def test_ambiguous_head_and_conflicting_original_contact(self):
        self.edges['other'] = Row(**vars(self.edges['head']))
        self.edges['other'].observation_id = ObservationId('other')
        self.assertIsNone(self.measure())
        del self.edges['other']
        self.points['head-4'].physical_position_interval_px = FiniteInterval(23, 24)
        self.assertIsNone(self.measure())

    def test_indirect_alias_and_registered_outer_group_do_not_count_twice(self):
        self.edges['bridge'] = Row(observation_id=ObservationId('bridge'), polarity=-1, raw_evidence_group_id=None,
            transition_ids=('end-3', 'start-4'), measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE)
        self.assertIsNone(self.measure())
        del self.edges['bridge']
        self.edges['head'].raw_evidence_group_id = self.edges['scan'].raw_evidence_group_id = ObservationId('shared')
        self.assertIsNone(self.measure())

    def test_missing_scene_and_changed_original_rgb(self):
        _verify_exterior_rays(self.front, self.pixels)
        self.pixels[300:340, 1:4] = 500
        with self.assertRaisesRegex(ValueError, 'original TIFF pixels'):
            _verify_exterior_rays(self.front, self.pixels)
        read = replace(self.front.relative_read, rgb_hex=self.pixels[300:, self.traces].tobytes().hex())
        self.guarded.terminal_reads[-1].front = replace(self.front, relative_read=read)
        self.assertIsNone(self.measure())

    def test_tail_stock_must_hold_at_every_trace(self):
        self.pixels[343:372, 2] = 6000
        read = replace(self.front.relative_read, rgb_hex=self.pixels[300:, self.traces].tobytes().hex())
        self.guarded.terminal_reads[-1].front = replace(self.front, relative_read=read)
        self.assertIsNone(self.measure())
