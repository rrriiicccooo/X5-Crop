"""A long stretch of stock is not itself a count or a photo boundary."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import EvidenceState, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState
from x5crop.detection.photo_geometry.native_literal_stock import (
    LiteralStockCoverage, LiteralStockPartition, literal_role_position, plan_literal_leader,
)
from x5crop.detection.photo_geometry.native_material_compartments import NativeMaterialCompartment, NativeMaterialPartition
from x5crop.detection.photo_geometry.native_optical_exterior import _signed_cuts, replay_optical_signed_cuts
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.template_frame_width import _literal_stock_anchors, _literal_stock_support
from x5crop.detection.photo_geometry.template_model import SeparatorRelation, SeparatorRelationKind, SequenceBindingUse
from x5crop.detection.photo_geometry.template_phase_model import SourceFrameWidthTopologyFact


class LiteralStockTest(unittest.TestCase):
    def setUp(self):
        self.query = Record(trace_positions_px=(10, 20, 30))
        self.template = Record(count=3, direction=1, frame_width_px=FiniteInterval(60., 80.))
        self.raw = {}
        self.edges = []
        bindings, facts = [None]*6, []
        self.scanner = self.edge('scanner', 10., -1).observation_id
        self.band = ObservationId('band')
        for role, x in ((0, 103.), (3, 249.), (5, 329.)):
            e = self.edge('edge-%d' % role, x, -1 if role % 2 else 1)
            self.edges.append(e)
            facts.append(Record(role_index=role, state=EvidenceState.SUPPORTED, observation_id=e.observation_id))
            bindings[role] = self.binding(e)
        self.fit = Record(template=self.template, role_bindings=bindings, adjacency_relations=())
        self.direct = Record(facts=facts)
        intervals = tuple((FiniteInterval(a, b), FiniteInterval(3., 37.))
                          for a, b in ((90., 175.), (180., 254.), (260., 340.)))
        parts = tuple(NativeMaterialCompartment(i, span, tuple((t, span) for t in self.query.trace_positions_px), ())
                      for i, (span, _) in enumerate(intervals, 1))
        coverage = LiteralStockCoverage(self.scanner, bindings[0].observation_id, (11, 101), (90, 98), '00',
            ((175, 180), (255, 260)), (self.scanner, self.edges[1].observation_id),
            (('00',), ('00',)), ('00', '00'), (('00',), ('00',)), intervals)
        positions = tuple((key, p.trace_coordinate_px, p.physical_position_interval_px) for key, p in self.raw.items())
        self.stock = LiteralStockPartition('source', 'query', 1, NativeMaterialPartition(parts, ()), positions, coverage)
        self.gap = FiniteInterval(-3., 6.)

    def edge(self, name, x, sign):
        traces = self.query.trace_positions_px
        interval = FiniteInterval(x-1., x+1.)
        ids = tuple(ObservationId(f'{name}-{t}') for t in traces)
        for t, key in zip(traces, ids, strict=True):
            self.raw[key] = Record(transition_id=key, polarity=sign, query_id=name, trace_coordinate_px=t,
                                   physical_position_interval_px=interval)
        return Record(observation_id=ObservationId(name), polarity=sign, canonical_position_px=x,
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE, evidence_state=BoundaryEvidenceState.SUPPORT,
            reference_trace_px=20., physical_line_region=PhysicalLineRegion(20., ((x-1., 0.), (x+1., 0.))),
            effective_full_position_interval_px=interval, trace_coordinates_px=traces, transition_ids=ids,
            sequence_connection_constraint=None)

    def binding(self, edge):
        line = Record(observation_id=edge.observation_id, physical_position_offset_px=FiniteInterval.exact(0.),
            reference_trace_px=20., physical_line_region=edge.physical_line_region, sequence_connection_constraint=None)
        return Record(observation_id=edge.observation_id, canonical_position_px=edge.canonical_position_px,
            full_position_interval_px=edge.effective_full_position_interval_px, evidence_group_id=self.band,
            line_evidence=line, use=SequenceBindingUse.PHASE_ANCHOR)

    def anchors(self):
        return _literal_stock_anchors(self.stock, self.fit, self.edges, self.direct)

    def test_two_inferences_and_one_inference_use_different_anchor_pairs(self):
        anchors = self.anchors()
        left = _literal_stock_support(1, self.gap, self.stock, self.fit, anchors)
        right = _literal_stock_support(2, self.gap, self.stock, self.fit, anchors)
        self.assertEqual(left.opposite_observation_ids, ('edge-0', 'edge-3'))
        self.assertEqual(right.opposite_observation_ids, ('edge-3', 'edge-5'))
        self.assertEqual(right.observed_seam_role_index, 3)
        self.assertEqual(right.original_signed_gap_interval_px, self.gap)
        fact = SourceFrameWidthTopologyFact(2, (4,), FiniteInterval(0., 6.), 2., EvidenceState.SUPPORTED, right)
        with self.assertRaises(ValueError):
            replace(fact, inferred_role_indices=(3,))
        with self.assertRaises(ValueError):
            replace(fact, stock_adjacency_support=replace(right, observed_seam_role_index=None))
        self.edges[1].polarity = 1
        self.assertIsNone(_literal_stock_support(2, self.gap, self.stock, self.fit, self.anchors()))

    def test_wrong_ordinal_missing_trace_shared_raw_peak_and_local_replacement_fail_closed(self):
        self.assertTrue(self.anchors())
        self.stock = replace(self.stock, raw_positions=self.stock.raw_positions[:-1])
        self.assertFalse(self.anchors())
        self.setUp()
        self.edges[2].transition_ids = self.edges[1].transition_ids
        self.assertFalse(self.anchors())
        self.setUp()
        self.fit.role_bindings[3].use = SequenceBindingUse.LOCAL_REFINEMENT
        self.assertFalse(self.anchors())
        self.setUp()
        self.fit.role_bindings[0].observation_id = self.scanner
        self.assertFalse(self.anchors())
        self.setUp()
        self.fit.role_bindings[5].canonical_position_px = 195.
        self.assertFalse(self.anchors())

    def test_slot_count_cannot_supply_a_missing_signed_departure(self):
        scanner = self.edge('scanner', 10., -1)
        edges = [scanner, *self.edges]
        work = Record(reserve=lambda *args: True)
        def read():
            return plan_literal_leader(self.query, edges, self.raw, self.template, work)
        self.assertIsNotNone(read())
        self.assertIsNone(plan_literal_leader(self.query, edges, self.raw, self.template, Record(reserve=lambda *a: False)))
        self.raw[self.edges[0].transition_ids[0]].polarity = -1
        self.assertIsNone(read())
        self.raw[self.edges[0].transition_ids[0]].polarity = 1
        edges.append(self.edge('another', 103., 1))
        self.assertIsNone(read())

    def test_measured_join_retains_center_protection_and_requires_both_original_faces(self):
        end = self.fit.role_bindings[3]
        start = self.binding(self.edge('peer', 268., 1))
        self.fit.role_bindings[4] = start
        self.fit.adjacency_relations = (SeparatorRelation(2, SeparatorRelationKind.NORMAL, FiniteInterval.exact(0.),
            0., self.band, end.observation_id, start.observation_id, FiniteInterval(17., 21.), 19.),)
        extent = self.stock.coverage.intervals[1][0]
        end.full_position_interval_px = FiniteInterval(248., 258.)
        def observe():
            return literal_role_position(self.fit, 3, extent, self.stock)
        self.assertEqual(observe(), FiniteInterval(248., 250.))
        self.assertEqual(end.full_position_interval_px.maximum, 258.)
        end.full_position_interval_px = FiniteInterval(248., 261.)
        self.assertIsNone(observe())
        end.full_position_interval_px = FiniteInterval(248., 258.)
        start.line_evidence.physical_position_offset_px = FiniteInterval.exact(1.)
        self.assertIsNone(observe())
        start.line_evidence.physical_position_offset_px = FiniteInterval.exact(0.)
        start.evidence_group_id = ObservationId('different')
        self.assertIsNone(observe())

    def test_dense_median_is_one_replayable_measurement_and_a_flat_column_is_not_a_rail(self):
        plan = Record(cell_count=2, cell_stride=32, kernels=(8, 16, 2))
        source = np.zeros((72, 64, 3), dtype=np.uint16)
        source[:35, :32] = 50000
        source[:, (8, 16, 24)] = 7000
        self.assertFalse(_signed_cuts(source, plan, 72).any())
        saved = []
        cuts = _signed_cuts(source, plan, 72, observed_medians=saved, subdivisions=8)
        self.assertTrue(cuts[35, 0])
        self.assertFalse(cuts[:, 1].any())
        np.testing.assert_array_equal(cuts, replay_optical_signed_cuts(saved, plan, 72))
        with self.assertRaises(ValueError):
            replay_optical_signed_cuts([saved[0][:-4]], plan, 72)
