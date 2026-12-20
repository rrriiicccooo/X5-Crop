"""A spectral crossing can complete a measured two-region role only on its own wall."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState, BoundaryRole
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_strip_binding import bind_strip_face, prepare_strip_bindings
from x5crop.detection.photo_geometry.native_strip_departure import (
    StripDeparture, StripDepartureRead, _spectral_contact,
)
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis as Basis, SeparatorMaterialPolarity,
)


class StripFaceBindingTest(unittest.TestCase):
    def setUp(self):
        self.traces = tuple(range(10, 91, 10))
        self.query = Row(query_id="q", trace_positions_px=self.traces,
                         boundary_axis_scale_px_per_mm=Row(maximum=40.))
        self.wall = Row(first=28, material=np.ones((24, 101), bool), original_stock_columns=(0, 101))
        self.colors = np.full((2, 9, 40, 3), 8000.)
        self.colors[:, :, 14:26] = 1000.
        self.planes = (np.asarray(paired_stock_color_planes(np.full((1, 3), 1000.))),)*2
        self.contact, self.channels = self.front(True)
        self.other = StripDeparture(2, Id("second"), self.front(False)[0])
        self.registered = {}
        self.edges = []
        for sign, x, name in ((-1, 27.5, "end"), (1, 51.5, "start")):
            for t in self.traces:
                key = Id(f"{name}:{t}")
                self.registered[key] = Row(transition_id=key, query_id="window", trace_coordinate_px=t,
                    localization_interval_px=Span(x-1, x+1), physical_position_interval_px=Span(x-3, x+3),
                    canonical_coordinate_px=x, polarity=sign, gradient_z=10., tone_z=10.,
                    left_tone_mean=80., right_tone_mean=80.+sign*20.)
            traces = self.traces[3:] if sign < 0 else self.traces
            self.edges.append(Row(observation_id=Id(name), polarity=sign,
                transition_ids=tuple(Id(f"{name}:{t}") for t in traces), trace_coordinates_px=traces,
                physical_line_region=PhysicalLineRegion(50., ((x, 0.),)), sequence_connection_constraint=None,
                evidence_state=BoundaryEvidenceState.SUPPORT, measurement_basis=Basis.DIRECT_TRACE,
                qualified_anchor_roles=(BoundaryRole.END if sign < 0 else BoundaryRole.START,)))
        self.bands = [Row(left_edge_observation_id=Id("end"), right_edge_observation_id=Id("start"),
            observation_id=Id("band"), gap_interval_px=Span(20., 28.), evidence_state=BoundaryEvidenceState.SUPPORT,
            material_polarity=SeparatorMaterialPolarity.DARK)]

    def front(self, end):
        return _spectral_contact(self.colors, self.wall, self.planes, ((14, 26),)*9,
                                 self.traces, 0, 2, 3, 6, (1, 3), 50., end, Span(-.5, 79.5),
                                 original=(self.colors == 1000).all(axis=-1))

    def bind(self):
        return bind_strip_face(self.query, 1, self.contact, self.channels, self.other, self.edges,
                               self.bands, self.registered, self.registered, 3)

    def test_own_partial_edge_and_missing_region_are_both_required(self):
        face = self.bind()
        self.assertEqual(face.additional_peaks, tuple((t, Id(f"end:{t}")) for t in self.traces[:3]))
        self.assertEqual(face.rising_channels, (0, 1, 2))
        read = StripDepartureRead("00"*12, (self.other,), (face,))
        with self.assertRaises(ValueError):
            replace(read, bindings=(replace(face, role_index=3),))
        with self.assertRaises(ValueError):
            replace(read, faces=(replace(self.other, contact_id=Id("foreign")),))
        self.assertIsNone(bind_strip_face(self.query, 3, self.contact, self.channels, self.other, self.edges,
                                         self.bands, self.registered, self.registered, 3))
        del self.registered["end:10"]
        self.assertIsNotNone(self.bind())
        del self.registered["end:30"]
        self.assertIsNone(self.bind())

    def test_no_vote_from_split_crossing_or_disagreement_between_scales(self):
        self.colors[1, 0, 10] = 1000.
        self.assertIsNone(self.front(True))
        self.colors[1, 0, 10:14] = 1000.
        self.assertIsNone(self.front(True))
        self.colors[1, 0, 10:14] = 8000.
        self.colors[0, 0, :14, 0] = 1000.
        self.colors[1, 2, :14, 1] = 1000.
        self.assertIsNone(self.front(True))

    def test_two_signed_departures_on_one_ray_preserve_the_conflict(self):
        self.colors[:, 0, 10:14] = 4000.
        original = (self.colors <= 4000).all(axis=-1)
        self.assertIsNone(_spectral_contact(self.colors, self.wall, self.planes,
            ((10, 26),) + ((14, 26),)*8, self.traces, 0, 2, 3, 6, (1, 3), 50., True,
            Span(-.5, 79.5), original=original))

    def test_shared_run_one_step_apart_does_not_mask_two_step_kernel_conflict(self):
        self.colors[0, 0, 12:14] = 4000.
        self.colors[1, 0, 13:14] = 4000.
        self.assertIsNone(_spectral_contact(self.colors, self.wall, self.planes,
            ((13, 26),) + ((14, 26),)*8, self.traces, 0, 2, 3, 6, (1, 3), 50., True,
            Span(-.5, 79.5), original=(self.colors <= 4000).all(axis=-1)))

    def test_no_borrowed_peak_or_disjoint_physical_line(self):
        point = self.registered["end:10"]
        point.query_id = "other"
        self.assertIsNone(self.bind())
        point.query_id = "window"
        point.physical_position_interval_px = Span(28., 30.)
        self.assertIsNone(self.bind())

    def test_competing_band_line_or_peak_cannot_be_ignored(self):
        self.bands.append(self.bands[0])
        self.assertIsNone(self.bind())
        self.bands.pop()
        self.edges.append(Row(**{**vars(self.edges[0]), "observation_id": Id("other")}))
        self.assertIsNone(self.bind())
        self.edges.pop()
        self.registered["second"] = Row(**{**vars(self.registered["end:10"]), "transition_id": Id("second")})
        self.assertIsNone(self.bind())

    def test_partial_budget_does_not_admit_a_single_wall(self):
        def prepare(visits):
            work = NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                persistent_input_bytes=0, maximum_temporary_bytes=10**8)
            out = prepare_strip_bindings(work, self.query, (), self.edges, self.bands, self.planes,
                                         720, 5040, 2, 4096)
            return out, visits-work.remaining_visits
        result, cost = prepare(10**8)
        self.assertEqual(result, {})
        self.assertIsNone(prepare(cost-1)[0])
