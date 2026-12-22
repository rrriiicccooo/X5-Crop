"""The last measured scene can constrain a tilted endpoint only through continuous original detail."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_interior_pair_conflict import (
    _may_miss_projected_cell, _original_envelope, _registered,
)
from x5crop.detection.photo_geometry.native_projected_scene import _connected_sites, measure_connected_scene
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse


class ConnectedSceneTest(unittest.TestCase):
    def setUp(self):
        self.image = np.full((80, 100, 3), 18000, dtype=np.uint16)
        self.anchor = Row(cell=Box(46, 60, 55, 69), scene_parent_id=ObservationId("terminal"))
        self.end = Row(high=True, chains=((None,), (self.anchor,)), signed_depths=((8, 10),),
                       exterior_id=ObservationId("scan"), end_samples=("", _rgb_bytes(self.image[60:69, 46:55])))
        self.texture = Row(projected_ends=self.end,
                           projected_band=Row(columns=(10, 75), transverse=Span(1., 98.)))
        self.query = Row(trace_positions_px=(17, 33, 50, 65, 80), boundary_axis_scale_px_per_mm=Span(42., 48.),
                         trace_axis_scale_px_per_mm=Span(42., 48.))

    def read(self, replay=None, visits=10**7):
        work = NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                       persistent_input_bytes=0, maximum_temporary_bytes=10**7)
        plane = np.column_stack((np.eye(3), np.full(3, -6500.)))
        limits = (np.array([54000]*3+[-2000]*3), np.array([62000]*3+[2000]*3),
                  np.full(3, 53000), np.full(3, 52000))
        return measure_connected_scene(None if replay else self.image, self.query, self.texture,
                                       (plane,)*3, np.full(3, 6600), limits, work, replay)

    def test_each_trace_retains_the_parent_and_all_underlying_samples(self):
        read = self.read()
        self.assertEqual(tuple(s.trace for s in read.sites), self.query.trace_positions_px)
        self.assertEqual({s.scene_parent_id for s in read.sites}, {self.anchor.scene_parent_id})
        self.assertTrue(all(s.cell.top == 66 for s in read.sites))
        self.assertEqual(read, self.read(read))
        self.assertIsNone(self.read(visits=0))
        with self.assertRaises(ValueError):
            self.read(replace(read, original_rgb_hex="0"*len(read.original_rgb_hex)))
        with self.assertRaises(ValueError):
            replace(read, sites=read.sites[:-1]+(replace(read.sites[-1], scene_parent_id=ObservationId("copy")),))

    def test_one_missing_region_or_a_thin_bridge_cannot_support_an_endpoint(self):
        self.image[60:67, 40] = 6000
        self.assertFalse(self.read().sites)
        self.image[66, 40] = 18000
        self.assertTrue(self.read().sites)
        self.image[60:69, 59] = 59000
        self.assertFalse(self.read().sites)
        self.image[60:69, 59] = 18000
        self.texture.projected_band.transverse = Span(20., 98.)
        self.assertIsNone(self.read())

    def test_earliest_side_uses_the_same_continuity_test(self):
        field = Box(0, 60, 100, 69)
        mask = np.ones((9, 100), bool)
        traces = self.query.trace_positions_px
        self.assertTrue(all(r.cell.top == 60 for r in _connected_sites(
            mask, field, self.anchor, traces, (3, 3), False)))
        mask[2, 50] = False
        self.assertFalse(_connected_sites(mask, field, self.anchor, traces, (3, 3), False))

    def test_reusing_peak_projection_keeps_the_whole_model_and_raw_intervals(self):
        edge = Row(reference_trace_px=50., full_position_interval_px=Span(8., 9.), transition_ids=("peak",))
        fits = (Row(model_full_role_intervals_px=(None, Span(9., 10.))),
                Row(model_full_role_intervals_px=(None, Span(10., 11.))))
        raw = {"peak": (20., Span(7., 60.))}
        prepared = _original_envelope(edge, fits, 1, raw)
        results = []
        for t in (20, 50, 85):
            ray = Row(cell=Box(t-1, 67, t+2, 70))
            args = (edge, fits, 1, ray, raw, 1, 80., 2)
            results.append(_may_miss_projected_cell(*args))
            self.assertEqual(results[-1], _may_miss_projected_cell(*args, prepared=prepared))
        self.assertEqual(results, [True, True, False])

    def test_omitting_unused_positions_keeps_all_angles_and_raw_checks(self):
        def edge(k, slope):
            return Row(reference_trace_px=50., transition_ids=(k,), measurement_basis=Basis.DIRECT_TRACE,
                       full_position_interval_px=Span(8., 9.), effective_full_position_interval_px=Span(8., 9.),
                       full_direction_interval_degrees=Span(-1., 1.), sequence_connection_constraint=None,
                       physical_line_region=Row(reference_trace_px=50., vertices=((8., slope), (9., 0.))),
                       position_protection_interval_px=None)
        edges = {0: edge(0, .01), 1: edge(1, .14)}
        raw = {i: (10., Span(7., 10.)) for i in edges}
        bindings = tuple(Row(observation_id=i, line_evidence=None, full_position_interval_px=Span(8., 9.),
                             use=SequenceBindingUse.PHASE_ANCHOR) for i in edges)
        fits = (Row(role_bindings=bindings),)*2
        all_positions, slope = _registered(fits, raw, edges, 50.)
        selected = ({0}, set())
        used, retained = _registered(fits, raw, edges, 50., position_roles=selected)
        self.assertEqual((slope, retained), (.14, .14))
        self.assertEqual(used[0][0], all_positions[0][0])
        self.assertFalse(used[1][0][1] or used[0][1][1])
        del raw[1]
        self.assertIsNone(_registered(fits, raw, edges, 50., position_roles=selected))
