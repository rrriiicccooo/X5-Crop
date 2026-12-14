"""A sloped original edge can complete only its own unassigned local role."""

from dataclasses import replace
import math
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState, BoundaryRole
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_raster_divider_contact import RasterDividerContact, RasterDividerWall
from x5crop.detection.photo_geometry.native_raster_local_face import measure_raster_local_faces
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity,
)


class RasterLocalFaceTest(unittest.TestCase):
    def setUp(self):
        traces = (6, 16, 26)
        self.query = Row(trace_positions_px=traces)
        self.template = Row(count=2, direction=1, gap_prior_px=FiniteInterval(1., 40.),
                            pitch_px=FiniteInterval(98., 103.), frame_width_px=FiniteInterval(69., 78.))
        self.band = Row(observation_id=ObservationId('band'), measurement_basis=SeparatorBandMeasurementBasis.DIRECT_TRACE,
                        material_polarity=SeparatorMaterialPolarity.DARK, evidence_state=BoundaryEvidenceState.SUPPORT,
                        gap_interval_px=FiniteInterval(29., 34.), material_support_region_count=2,
                        left_edge_observation_id=ObservationId('left'), right_edge_observation_id=ObservationId('right'))
        contact = RasterDividerContact((44, 50), False, (60000,)*3, ((0, 3, 1),)*6)
        self.wall = RasterDividerWall(44, np.ones((6, 33), dtype=bool), contact)
        self.pixels = np.full((110, 33, 3), 300, dtype='<u2')
        self.edges, self.raw = {}, {}
        for name, pos, sign, role in (('left', 30.5, -1, (BoundaryRole.END,)), ('right', 62.5, 1, ())):
            identity = ObservationId(name)
            keys = tuple(ObservationId(f'{name}-{t}') for t in traces)
            for key, t in zip(keys, traces, strict=True):
                x = pos + .1 * (t - 16.)
                self.raw[key] = Row(query_id='original', trace_coordinate_px=t, polarity=sign,
                                    physical_position_interval_px=FiniteInterval(x - 2., x + 2.))
                cut = math.floor(x) + 1
                if sign > 0:
                    self.pixels[cut:, t] = 14000
                else:
                    self.pixels[:cut, t] = 14000
            self.edges[identity] = Row(observation_id=identity, transition_ids=keys, trace_coordinates_px=traces,
                evidence_state=BoundaryEvidenceState.SUPPORT,
                measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE, qualified_anchor_roles=role,
                sequence_connection_constraint=None, polarity=sign, full_position_interval_px=FiniteInterval(pos-3., pos+3.),
                physical_line_region=PhysicalLineRegion(16., ((pos, .1),)), canonical_position_px=pos,
                canonical_direction_degrees=math.degrees(math.atan(-.1)), reference_trace_px=16.)

    def read(self, *, budget=10**7, replay=None, bands=None):
        work = NativeCompartmentBudget('source', 'lane', available_value_visits=budget,
                                       persistent_input_bytes=0, maximum_temporary_bytes=10**7)
        rows = measure_raster_local_faces(self.pixels if replay is None else None, self.pixels.shape[:2],
            self.query, self.template, (self.wall,), ((44, 50),), (self.pixels[44:50].tobytes().hex(),),
            (self.band,) if bands is None else bands, self.edges, self.raw, (2, 4, 1), work, replay=replay)
        return rows, work.steps

    def test_signed_original_cut_at_each_trace_and_replay(self):
        saved, steps = self.read()
        face, = saved
        self.assertTrue(face.complete)
        self.assertEqual((face.role_index, face.ray_cuts), (2, (62, 63, 64)))
        self.assertEqual(self.read(replay=saved), (saved, steps))
        self.assertFalse(self.read(budget=sum(s.value_visit_bound for s in steps)-1)[0])
        with self.assertRaises(ValueError):
            self.read(replay=(replace(face, ray_cuts=(63,)*3),))
        with self.assertRaises(ValueError):
            self.read(replay=(replace(face, original_rgb_hex='0000'+face.original_rgb_hex[4:]),))
        with self.assertRaises(ValueError):
            self.read(replay=())
        self.template.direction = -1
        self.assertEqual(self.read()[0][0].role_index, 1)
        self.edges['left'].qualified_anchor_roles = ()
        left, right = self.read()[0]
        self.assertEqual((left.role_index, left.ray_cuts), (2, (30, 31, 32)))
        self.assertEqual(right.role_index, 1)

    def test_no_repair_of_missing_or_incompatible_measured_pixels(self):
        edge = self.edges['right']
        edge.physical_line_region = PhysicalLineRegion(16., ((62.5, 0.),))
        self.assertFalse(self.read()[0][0].complete)
        edge.physical_line_region = PhysicalLineRegion(16., ((62.5, .1),))
        self.pixels[64, 26] = 300
        face = self.read()[0][0]
        self.assertEqual(face.ray_cuts, (62, 63, None))
        self.assertFalse(face.complete)
        self.assertEqual(self.read(replay=(face,))[0], (face,))

    def test_no_transfer_from_partner_other_query_or_registered_opposite(self):
        self.assertFalse(self.read(bands=(self.band, self.band))[0])
        self.raw['left-6'].query_id = 'other'
        self.assertFalse(self.read()[0])
        self.raw['left-6'].query_id = 'original'
        self.raw['right-6'].polarity = -1
        self.assertFalse(self.read()[0])
        self.raw['right-6'].polarity = 1
        self.edges['right'].qualified_anchor_roles = (BoundaryRole.END,)
        self.assertFalse(self.read()[0])
        self.edges['right'].qualified_anchor_roles = ()
        self.wall.material[3, 16] = False
        self.assertFalse(self.read()[0])
        self.wall.material[3, 16] = True
        self.wall.contact = replace(self.wall.contact, depths=((1, 3, 1),)*6)
        self.assertFalse(self.read()[0])
