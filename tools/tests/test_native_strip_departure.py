"""Counterexamples for same-ray strip departures and complete historical bindings."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_interior_pair_conflict import refute_strip_departure
from x5crop.detection.photo_geometry.native_strip_departure import (
    StripDeparture, _attached_run, _front, _wide_range, measure_strip_departures,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse as Use


class StripDepartureTest(unittest.TestCase):
    def test_read_only_needed_wide_bins_replay_and_budget(self):
        traces = tuple(range(20, 261, 30))
        scale = Row(maximum=40.)
        query = Row(query_id="strip", trace_positions_px=traces, boundary_axis_scale_px_per_mm=scale,
                    trace_axis_scale_px_per_mm=scale)
        source = np.full((600, 281, 3), 8000, np.uint16)
        walls = tuple(Row(first=x, material=np.ones((20, 281), bool), original_stock_columns=(0, 281))
                      for x in (190, 390))
        for w in walls:
            source[w.first:w.first+20] = 1000
        planes = np.asarray(paired_stock_color_planes(np.array([[1000., 1000., 1000.]])))
        rows = source[::2, traces].transpose(1, 0, 2).astype("<u4")*2
        def read(pixels, saved=None, budget=10**8):
            work = NativeCompartmentBudget('s', 'l', available_value_visits=budget,
                persistent_input_bytes=0, maximum_temporary_bytes=10**8)
            result = measure_strip_departures(pixels, source.shape[:2], query, walls, ((0, 300),),
                rows.tobytes().hex(), planes, 60., work, saved)
            return result, work.steps
        result, paid = read(source)
        self.assertEqual(tuple(f.role_index for f in result.faces), (1, 2, 3, 4))
        self.assertEqual(read(None, result), (result, paid))
        self.assertLess(len(result.additional_medians_hex), 24*len(traces)*2*70)
        self.assertIsNone(read(source, budget=sum(s.value_visit_bound for s in paid)-1)[0])
        with self.assertRaises(ValueError):
            read(None, replace(result, additional_medians_hex=result.additional_medians_hex[:-24]))
        walls[0].material[:, traces[2]] = False
        self.assertEqual(tuple(f.role_index for f in read(source)[0].faces), (3, 4))

    def test_never_choose_between_runs_or_bridge_a_hole_in_the_original_component(self):
        stock = np.zeros((2, 24), bool)
        stock[:, 5:18] = True
        wall = Row(first=12, material=np.ones((20, 11), bool), original_stock_columns=(0, 11))
        def run():
            return _attached_run(stock, wall, 5, 0, 2, (1, 3))
        self.assertEqual(run(), (5, 18))
        stock[1, 10] = False
        self.assertIsNone(run())
        stock[1, 10] = True
        wall.material[:, :5] = wall.material[:, 6:] = False
        self.assertIsNone(run())
        local = stock.copy()
        self.assertEqual(_wide_range(local, 6, 16, 3), (1, 22))
        local[0, 6:16] = False
        self.assertIsNone(_wide_range(local, 6, 16, 3))

    def test_a_split_or_one_weak_channel_cannot_vote_on_its_ray(self):
        traces = tuple(range(5, 90, 10))
        colors = np.full((2, len(traces), 24, 3), 1000.)
        colors[:, :, 10:] = 8000.
        def front():
            return _front(colors, (colors == 1000).all(axis=3), ((2, 10),)*len(traces), traces, 0, 2, 3, 6, 2,
                          45., False, Span(-.5, 47.5))
        self.assertEqual(front().three_channel_traces, traces)
        colors[0, 1, 11:14] = 1000.
        self.assertNotIn(traces[1], front().three_channel_traces)
        self.assertEqual(front().trace_intervals[1], Span(-.5, 47.5))
        colors[1, 3, 10:, 2] = 1000.
        self.assertNotIn(traces[3], front().three_channel_traces)
        colors[:, :3, 10:, 2] = 1000.
        self.assertIsNone(front())

    def test_require_all_anchor_rays_every_version_and_two_independent_chains(self):
        traces = tuple(range(5, 90, 10))
        peaks = tuple(Id(f'p:{t}') for t in traces)
        loc, measured = Span(188., 192.), Span(118., 122.)
        record = PhysicalLineRegion(45., ((189., .01), (191., -.01)))
        contact = Row(three_channel_traces=traces, trace_intervals=(measured,)*len(traces),
                      sites=((120,),)*len(traces), region=PhysicalLineRegion(45., ((120., 0.),)))
        face = StripDeparture(2, Id('wall'), contact)
        raw = {p: (t, loc) for p, t in zip(peaks, traces, strict=True)}
        part = Row(original_trace_bounds=tuple((t, loc) for t in traces))
        roles = Row(direction=1, compartments=(part,)*3, positions_by_transition=raw)
        texture = Row(strip_chains=(('a', 'b', 'c'), ('d', 'e', 'f')))
        optical = Row(strip_departures=Row(faces=(face,)), paired_texture=texture)
        divider = Row(direction=1, roles=roles, source_shape=(800, 91), connected_optical=optical)
        key = Id('edge')
        edge = Row(observation_id=key, full_position_interval_px=loc, effective_full_position_interval_px=loc,
                   position_protection_interval_px=None, evidence_state=BoundaryEvidenceState.SUPPORT,
                   reference_trace_px=45., physical_line_region=record, sequence_connection_constraint=None,
                   transition_ids=peaks, trace_coordinates_px=traces, measurement_basis=Basis.DIRECT_TRACE)
        line = Row(observation_id=key, reference_trace_px=45., physical_line_region=record,
                   physical_position_offset_px=Span.exact(0.), sequence_connection_constraint=None)
        binding = Row(observation_id=key, use=Use.PHASE_ANCHOR, full_position_interval_px=loc, line_evidence=line)
        def fit(span=loc):
            return Row(template=Row(count=3, direction=1), model_full_role_intervals_px=(span,)*6,
                       role_bindings=(None, None, binding, None, None, None), adjacency_relations=())
        def check(second, limit=10**6):
            return refute_strip_departure(divider, (fit(), second), {key: edge}, 11, limit)
        proof, cost = check(fit())
        self.assertEqual((proof.observation_id, proof.strip_wall_ordinal), (key, 1))
        self.assertIsNone(check(fit(), cost-1)[0])
        self.assertIsNone(check(fit(measured))[0])
        with self.assertRaises(ValueError):
            replace(proof, strip_wall_ordinal=2)
        with self.assertRaises(ValueError):
            replace(proof, contact_extent=Span.exact(300.))
        contact.three_channel_traces = traces[1:]
        self.assertIsNone(check(fit())[0])
        contact.three_channel_traces = traces
        raw[peaks[3]] = (traces[3], measured)
        self.assertIsNone(check(fit())[0])
        raw[peaks[3]] = (traces[3], loc)
        contact.trace_intervals = tuple(loc if t == traces[4] else measured for t in traces)
        self.assertIsNone(check(fit())[0])
        contact.trace_intervals = (measured,)*len(traces)
        other = fit()
        other.adjacency_relations = ('contact',)
        self.assertIsNone(check(other)[0])
        texture.strip_chains = texture.strip_chains[:1]
        self.assertIsNone(check(fit())[0])
