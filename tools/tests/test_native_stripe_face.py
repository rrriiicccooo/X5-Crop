"""Counterexamples for stock-to-scene association on registered native stripes."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryEvidenceState, BoundaryRole
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_stripe_face import _same_line, measure_stripe_partition
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis


class StripeFaceTest(unittest.TestCase):
    def setUp(self):
        traces = (8, 20, 32, 44, 56)
        self.query = Row(query_id='baseline', trace_positions_px=traces, lane_id='lane', boundary_axis=BoundaryAxis.Y,
                         trace_axis_scale_px_per_mm=PositiveInterval(20., 20.),
                         boundary_axis_scale_px_per_mm=PositiveInterval(20., 20.))
        self.window = Row(**vars(self.query))
        self.window.query_id = 'registered-window'
        self.walls = tuple(Row(first=i, material=np.ones((8, 64), bool)) for i in (24, 112))
        self.stock = Row(observation_id=ObservationId('material'), planes=((1., 0., 0., -100.),))
        self.texture = Row(regional_chains=((0, 1, 2),)*6)
        self.rows = np.full((5, 144, 3), 100, dtype='<u4')
        self.rows[:, 46:100] = 5000
        self.edges = []
        self.raw = {}
        for high in (False, True):
            points = []
            polarity = -1 if high else 1
            for t in traces[:3]:
                identity = ObservationId(f'peak-{high}-{t}')
                self.raw[identity] = Row(transition_id=identity, polarity=polarity, trace_coordinate_px=t,
                                         query_id=self.window.query_id)
                points.append(identity)
            self.edges.append(Row(qualified_anchor_roles=(BoundaryRole.END if high else BoundaryRole.START,),
                observation_id=ObservationId(f'boundary-{high}'), transition_ids=tuple(points), polarity=polarity,
                evidence_state=BoundaryEvidenceState.SUPPORT, trace_coordinates_px=traces[:3],
                measurement_basis=Basis.DIRECT_TRACE, sequence_connection_constraint=None,
                physical_line_region=PhysicalLineRegion(32., ((99.5 if high else 45.5, 0.),))))
        self.measurement = Row(coverage=Row(complete=True), query=self.window, transitions=tuple(self.raw.values()))

    def faces(self, direction=1, *, visits=10**9, memory=10**8):
        self.work = NativeCompartmentBudget('source', 'lane', available_value_visits=visits,
                                           persistent_input_bytes=0, maximum_temporary_bytes=memory)
        template = Row(count=3, direction=direction, gap_prior_px=FiniteInterval(8., 32.))
        return measure_stripe_partition(self.query, (144, 64), template, self.walls, ((0, 144),),
            (self.rows*2).tobytes().hex(), self.stock, self.texture, self.edges, self.raw, (self.measurement,), self.work)[0]

    def test_distinct_original_windows_use_the_same_lattice_in_both_directions(self):
        faces = self.faces()
        self.assertEqual([(f.role_index, f.edge_id) for f in faces], [(2, self.edges[0].observation_id),
                                                                    (3, self.edges[1].observation_id)])
        self.assertEqual([len(f.contacts) for f in faces], [5, 5])
        for e in self.edges:
            e.qualified_anchor_roles = (BoundaryRole.START if e.polarity < 0 else BoundaryRole.END,)
        self.assertEqual([f.role_index for f in self.faces(-1)], [3, 2])
        self.window.trace_positions_px = (8, 20, 32, 44, 55)
        self.assertFalse(self.faces(-1))

    def test_every_trace_and_a_single_color_channel_are_required(self):
        self.stock.planes = ((1., 1., 0., -200.),)
        self.rows[0, 46:100] = (5000, 120, 120)
        self.rows[-1, 46:100] = (400, 5000, 120)
        self.assertEqual(len(self.faces()), 2)
        self.rows[-1, 46:100, 0] = 200
        self.assertFalse(self.faces())
        self.rows[-1, 46:100] = (5000, 120, 100)
        self.assertFalse(self.faces())

    def test_stop_at_first_hole_or_detached_wall(self):
        self.rows[-1, 106] = 5000
        self.assertEqual([f.role_index for f in self.faces()], [2])
        self.walls[0].material[:, 44] = False
        self.assertFalse(self.faces())

    def test_no_role_for_copied_line_wrong_peak_or_incomplete_query(self):
        alias = Row(**vars(self.edges[1]))
        alias.observation_id = ObservationId('competing')
        alias.measurement_basis = Basis.DIRECT_WITH_AGGREGATE
        self.edges.append(alias)
        self.assertEqual([f.role_index for f in self.faces()], [2])
        self.edges.pop()
        self.raw[self.edges[0].transition_ids[0]].polarity = -1
        self.assertEqual([f.role_index for f in self.faces()], [3])
        self.measurement.coverage.complete = False
        self.assertFalse(self.faces())

    def test_no_mixing_slope_states_or_interpolating_outside_the_bins(self):
        region = PhysicalLineRegion(0., ((100., -.1), (100., .1)))
        self.assertFalse(_same_line(region, ((-10, 101, FiniteInterval(100.5, 101.5)),
                                             (10, 101, FiniteInterval(100.5, 101.5))), 0))
        self.assertFalse(_same_line(PhysicalLineRegion(0., ((100., .1),)),
                                    ((0, 100, FiniteInterval(99.5, 100.5)),), 5))

    def test_evidence_cannot_survive_a_missing_chain_or_partial_budget(self):
        face, _ = self.faces()
        with self.assertRaises(ValueError):
            replace(face, contacts=face.contacts[::-1])
        step, = self.work.steps
        self.assertFalse(self.faces(visits=step.value_visit_bound-1))
        self.assertFalse(self.faces(memory=step.live_byte_bound-1))
        self.texture.regional_chains = ()
        self.assertFalse(self.faces())
        self.assertFalse(self.work.steps)
