"""An unbroken scanner-to-stock transition can veto a fixed outer role, never locate a photo."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_tapered_terminal import exterior_conflict, measure_stock_ends
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse as Use


class StockEndsTest(unittest.TestCase):
    def setUp(self):
        self.source = np.full((512, 61, 3), 19000, dtype=np.uint16)
        self.traces = (8, 19, 30, 41, 52)
        self.query = Row(trace_positions_px=self.traces)
        self.edges, self.raw = {}, {}
        self.chains = [[], []]
        for high, x in enumerate((64, 447)):
            pixels = self.source[::-1] if high else self.source
            pixels[:64] = 60000
            pixels[64:88] = 1000
            sign = 2*high-1
            key = Id(f'end:{x}')
            peaks = tuple(Id(f'p:{x}:{t}') for t in self.traces)
            for p, t in zip(peaks, self.traces, strict=True):
                self.raw[p] = Row(transition_id=p, trace_coordinate_px=t, polarity=sign, query_id='q',
                    canonical_coordinate_px=x, physical_position_interval_px=Span(x-6., x+6.))
            self.edges[key] = Row(observation_id=key, evidence_state=BoundaryEvidenceState.SUPPORT, polarity=sign,
                reference_trace_px=30., canonical_position_px=x, transition_ids=peaks, trace_coordinates_px=self.traces,
                measurement_basis=Basis.DIRECT_TRACE, raw_evidence_group_id=None, sequence_connection_constraint=None,
                physical_line_region=PhysicalLineRegion(30., ((float(x), 0.),)),
                effective_full_position_interval_px=Span(x-8., x+8.), position_protection_interval_px=None,
                full_direction_interval_degrees=Span(-1., 1.))
            for i, t in enumerate((19, 41)):
                a = 100+16*i
                y = 512-a-12 if high else a
                self.chains[i].append(Row(cell=Box(t-4, y, t+5, y+12), trace=t, separate_from_stock=True,
                    scene_parent_id=Id(f'c:{x}:{i}'), original_rgb_hex=_rgb_bytes(self.source[y:y+12, t])))

    def measure(self, replay=None, visits=10**8):
        work = NativeCompartmentBudget('scan', 'lane', available_value_visits=visits,
                                       persistent_input_bytes=0, maximum_temporary_bytes=10**8)
        limits = (np.array((59000,)*3+(-1000,)*3), np.array((61000,)*3+(1000,)*3),
                  np.full(3, 58000), np.full(3, 57000))
        reads = measure_stock_ends(self.source if replay is None else None, (512, 61), self.query, 160,
            self.edges, self.raw, Row(planes=((1., 0., 0., -1000.),)), limits, (12, 24, 3),
            self.chains, work, None if replay is None else Row(terminals=replay))
        return reads, work.steps

    def test_whole_barrier_replay_and_budget(self):
        readings, steps = self.measure()
        self.assertEqual([r.face.stock for r in readings], [Box(27, 64, 34, 88), Box(27, 424, 34, 448)])
        self.assertEqual(self.measure(readings), (readings, steps))
        visits = sum(s.value_visit_bound for s in steps)
        self.assertEqual(self.measure(visits=visits-1)[0], readings[:1])
        with self.assertRaises(ValueError):
            self.measure(readings[:1])
        with self.assertRaises(ValueError):
            replace(readings[0], high=True)

    def test_disconnected_second_wall_other_scene_or_foreign_peak_cannot_vote(self):
        original = self.source.copy()
        for area, level in (((slice(64, 88), 24), 19000), ((slice(94, 99), slice(None)), 1000),
                            ((slice(92, 116), slice(16, 23)), 1250), ((107, 19), 20000), ((23, 32), 12000)):
            self.source[:] = original
            self.source[area] = level
            reads, _ = self.measure()
            self.assertIsNone(reads[0].face)
            self.assertIsNotNone(reads[1].face)
            self.assertEqual(self.measure(reads)[0], reads)
        self.source[:] = original
        self.raw['p:64:30'].query_id = 'other'
        self.assertEqual([r.high for r in self.measure()[0]], [True])
        self.raw['p:64:30'].query_id = 'q'
        self.raw['p:64:30'].canonical_coordinate_px = 68.
        self.assertIsNone(self.measure()[0][0].face)

    def test_no_transfer_to_neighbor_or_shifted_or_wider_variant(self):
        reads, _ = self.measure()
        ends = tuple(r.face for r in reads)
        parts = (Row(source_normal_extent_px=Span(-.5, 511.5)),)*4
        for i, face in zip((0, 7), ends, strict=True):
            edge = self.edges[face.edge_id]
            line = Row(observation_id=face.edge_id, reference_trace_px=30., physical_line_region=edge.physical_line_region,
                    sequence_connection_constraint=None, physical_position_offset_px=Span.exact(0.),
                    fit_direction_interval_degrees=Span(-1., 1.))
            span = edge.effective_full_position_interval_px
            binding = Row(observation_id=face.edge_id, use=Use.PHASE_ANCHOR,
                          full_position_interval_px=span, line_evidence=line)
            fit = Row(model_full_role_intervals_px=(span,)*8)
            def conflict(role=i, variants=(fit,)):
                return exterior_conflict(ends, parts, role, edge, (binding,), 6, variants)
            self.assertEqual(conflict().observation_id, face.edge_id)
            self.assertIsNone(conflict(i ^ 1))
            fit.model_full_role_intervals_px = (Span(60., 450.),)*8
            self.assertIsNone(conflict())
            fit.model_full_role_intervals_px = (span,)*8
            binding.use = Use.LOCAL_REFINEMENT
            self.assertIsNone(conflict())
            self.assertIsNotNone(conflict(variants=()))
            line.physical_position_offset_px = Span(-1., 1.)
            self.assertIsNone(conflict(variants=()))
