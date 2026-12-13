"""A terminal correction cannot invent the other face of a measured divider."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_connected_stock_face import connected_guard_cuts, connected_stock_face
from x5crop.detection.photo_geometry.native_raster_raw_guards import RawDividerGuard, attach_registered_face_peers
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis
from x5crop.detection.photo_geometry.robust_line_fit import physical_line_region


class ConnectedStockFaceTest(unittest.TestCase):
    def setUp(self):
        self.traces = (6, 14, 22, 30, 38, 46)
        self.query = Row(trace_positions_px=self.traces, boundary_axis_scale_px_per_mm=PositiveInterval.exact(48.))
        self.raw = {}
        self.guard = Row(first=100, material=np.zeros((44, 53), dtype=bool))
        self.guard.material[8:24] = True
        self.guard.material[13:18, 12:17] = False  # An enclosed, high-contrast hole
        self.pixels = np.full((300, 53, 3), 20000, dtype=np.uint16)
        self.pixels[100:144][self.guard.material] = 0
        self.refs = tuple(Row(radius_px=radius, planes=((1., 0., 0., -400.),)) for radius in (5, 11))
        self.edges = {}
        bounds = FiniteInterval(111., 128.)
        for i, basis in enumerate((Basis.DIRECT_TRACE, Basis.CROSS_HEIGHT_AGGREGATE)):
            identity = ObservationId(f'edge:{i}')
            ids = tuple(ObservationId(f'raw:{i}:{t}') for t in self.traces)
            for key, trace in zip(ids, self.traces, strict=True):
                self.raw[key] = Row(query_id='query', trace_coordinate_px=trace, transition_id=key, polarity=1,
                                    physical_position_interval_px=bounds)
            self.edges[identity] = Row(observation_id=identity, polarity=1, transition_ids=ids,
                physical_line_region=physical_line_region(tuple((t, bounds) for t in self.traces), .02, 26.),
                measurement_basis=basis, full_direction_interval_degrees=FiniteInterval(-1., 1.),
                sequence_connection_constraint=None)
        self.direct, self.peer = self.edges.values()

    def budget(self, visits=100000000):
        return NativeCompartmentBudget('source', 'lane', available_value_visits=visits,
                                       persistent_input_bytes=0, maximum_temporary_bytes=100000000)

    def test_only_unique_same_query_overlap_can_join_a_single_face(self):
        parent, peer = self.edges
        resolution = Row(final_edge_observation_id=parent, compatible_existing_edge_ids=(parent,),
                         support_observation_id=peer)
        guard = RawDividerGuard((), (parent,), (100, 144), tuple((t, 111, 128) for t in self.traces))

        def attach(budget=None):
            return attach_registered_face_peers((guard,), self.edges, (resolution,), self.raw, self.traces,
                                                budget or self.budget())

        self.assertEqual(attach(), (replace(guard, right_ids=(parent, peer)),))
        self.assertEqual(attach(self.budget(1)), ())
        resolution.compatible_existing_edge_ids = (parent, peer)
        self.assertEqual(attach(), (guard,))
        resolution.compatible_existing_edge_ids = (parent,)
        row = self.raw[self.peer.transition_ids[1]]
        row.query_id = 'other'
        self.assertEqual(attach(), (guard,))
        row.query_id = 'query'
        row.physical_position_interval_px = FiniteInterval(145., 160.)
        self.assertEqual(attach(), (guard,))

    def test_only_the_open_flank_counts_and_reversal_preserves_the_contact(self):
        mask = self.guard.material
        cuts = connected_guard_cuts(mask, self.traces, 3, False)
        self.assertEqual(cuts, ((24,)*7,)*6)
        self.assertEqual(connected_guard_cuts(mask[::-1], self.traces, 3, True), ((20,)*7,)*6)
        mask[17:25, 13] = False  # Open the hole on this side
        self.assertFalse(connected_guard_cuts(mask, self.traces, 3, False))
        mask[:, 13] = False  # The two flanks now meet
        self.assertFalse(connected_guard_cuts(mask, self.traces, 3, False))

    def measure(self, pixels, stored=None, budget=None):
        return connected_stock_face(pixels, self.guard, ObservationId('stock'), self.direct, self.peer,
            self.raw, self.refs, self.query, False, budget or self.budget(), stored=stored)

    def test_replay_rechecks_every_strip_and_both_reference_scales(self):
        link, encoded = self.measure(self.pixels)
        self.assertEqual(tuple(r.trace for r in link.samples), self.traces)
        self.assertEqual({r.observed_center_px for r in link.samples}, {FiniteInterval(123., 124.)})
        self.assertEqual(self.measure(None, encoded), (link, encoded))
        with self.assertRaisesRegex(ValueError, 'original spectral strip'):
            self.measure(None, encoded[:-12])
        self.assertIsNone(self.measure(None, '0'*len(encoded))[0])
        self.refs[-1].planes = ((1., 0., 0., -60000.),)
        self.assertIsNone(self.measure(None, encoded)[0])
        self.assertEqual(self.measure(None, budget=self.budget(1)), (None, ''))

    def test_one_missing_strip_or_different_raw_interval_blocks_the_whole_face(self):
        self.pixels[124:, 19:26] = 0
        self.assertIsNone(self.measure(self.pixels)[0])
        self.pixels[124:, 19:26] = 20000
        self.raw[self.direct.transition_ids[-1]].physical_position_interval_px = FiniteInterval(111., 119.)
        self.assertIsNone(self.measure(self.pixels)[0])
