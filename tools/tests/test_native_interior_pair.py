"""Source-only contacts on either side of the registered stock donor."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, NATIVE_CODE
from x5crop.detection.photo_geometry.native_aperture_rim import _physical_cell_rim_height
from x5crop.detection.photo_geometry.native_interior_pair import InteriorPairRead, _complete_rows, _pair
from x5crop.detection.photo_geometry.native_interior_pair_conflict import covers_interior_pair, refute_interior_pair
from x5crop.detection.photo_geometry.native_separated_rim import _Rim, _first_shoulder, _gap_traces
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse as Use


class InteriorContactsTest(unittest.TestCase):
    def setUp(self):
        self.traces = tuple(range(5, 90, 10))
        self.query = Row(trace_positions_px=self.traces, boundary_axis_scale_px_per_mm=Span.exact(84.),
                         query_id="query", lane_id="lane")
        self.template = Row(count=4, direction=1, frame_width_px=Span(140., 260.), pitch_px=Span.exact(400.))
        self.colors = np.full((len(self.traces), 160, 3), 1000.)
        self.colors[:, 20:60] = 30000.
        self.colors[:, 100:140] = 30000.
        self.chains = tuple(tuple(Row(cell=Box(20+t, p, 23+t, p+20)) for p in (5, 180, 580, 760))
                            for t in (0, 20))

    def measure(self):
        fronts, width = _pair(self.colors, 0, (0, 80, 160), self.query, self.template, "scan", 2, 5, 45.,
                              np.array([[1., 0., 0., -1100.]]), np.full(3, 60000.), 2, self.chains)
        return InteriorPairRead(2, "", fronts, width)

    def test_all_distinct_contacts_and_both_content_chains_are_required(self):
        pair = self.measure()
        self.assertEqual(len(pair.evidence.pairs), 2)
        self.assertEqual([set(f.cuts) for f in pair.fronts], [{100}, {300}, {500}, {700}])
        self.assertGreater(pair.evidence.pairs[0].width_px.minimum, self.template.frame_width_px.minimum)
        before = self.colors.copy()
        for change in ((0, 62), (slice(None), 40)):
            with self.subTest(change=change):
                self.colors[change] = 30000. if change[1] == 62 else 1000.
                self.assertIsNone(self.measure().evidence)
                self.colors[:] = before
        self.colors[:3, 20:60, 1] = 1100.
        self.assertIsNone(self.measure().evidence)
        self.colors[:] = before
        self.chains[1][2].cell = Box(40, 501, 43, 521)
        self.assertIsNone(self.measure().evidence)
        with self.assertRaises(ValueError):
            replace(pair, first_ordinal=1)
        with self.assertRaises(ValueError):
            replace(pair, fronts=pair.fronts[::-1])

    def test_only_unread_medians_can_be_completed(self):
        source = np.arange(60*11*3, dtype=np.uint16).reshape(60, 11, 3)
        original = np.full((2, 4, 3), 128, np.uint32)
        original[0, 2] = original[1, 1] = 131071
        def read(image, saved):
            return _complete_rows(image, original, 3, 7, (2, 7), 5, 1, saved)
        rows, data = read(source, None)
        self.assertEqual(len(data), 48)
        self.assertTrue(np.all(rows[:, 0] == 64))
        self.assertTrue(np.array_equal(rows[0, 2], source[27, 2]))
        self.assertTrue(np.array_equal(rows[1, 1], source[22, 7]))
        self.assertTrue(np.array_equal(read(None, InteriorPairRead(2, data))[0], rows))
        self.assertTrue(np.all(original[0, 2] == 131071))
        for altered in (data[:-1], data+"00", "f"*48):
            with self.assertRaises(ValueError):
                read(None, InteriorPairRead(2, altered))

    def divider(self):
        pair = self.measure()
        roles = Row(compartments=(Row(original_trace_bounds=tuple((t, None) for t in self.traces)),)*4,
                    positions_by_transition={})
        optical = Row(interior_pair=pair, sustained_stock=Row(chains=self.chains))
        return Row(roles=roles, direction=1, width_axis=BoundaryAxis.X, source_shape=(800, 91),
                   connected_optical=optical, partition=Row(unassigned=()))

    def test_protection_keeps_both_chains_and_original_unclipped_contacts(self):
        divider = self.divider()
        def window(a, b):
            corners = ((a, 0), (b, 0), (b, 80), (a, 80))
            return Row(required_source_footprint=corners, requested_source_footprint=corners)
        proof = Row(common_outputs=(window(0, 50), window(50, 350), window(450, 750), window(750, 800)))
        self.assertTrue(covers_interior_pair(proof, divider))
        proof.common_outputs[1].required_source_footprint = window(80, 350).required_source_footprint
        self.assertFalse(covers_interior_pair(proof, divider))
        proof.common_outputs[1].requested_source_footprint = proof.common_outputs[1].required_source_footprint
        self.assertFalse(covers_interior_pair(proof, divider))

    def test_one_surviving_phase_raw_peak_or_exhausted_budget_prevents_exclusion(self):
        divider = self.divider()
        key = Id("edge")
        peaks = tuple(Id(f"peak:{t}") for t in self.traces)
        narrow = Span(189., 191.)
        angle = Span(-1., 1.)
        region = PhysicalLineRegion(45., ((189., -.01), (191., .01)))
        edge = Row(observation_id=key, reference_trace_px=45., full_position_interval_px=narrow,
                   effective_full_position_interval_px=narrow, full_direction_interval_degrees=angle,
                   transition_ids=peaks, trace_coordinates_px=self.traces, measurement_basis=Basis.DIRECT_TRACE,
                   physical_line_region=region, sequence_connection_constraint=None, position_protection_interval_px=None)
        line = Row(observation_id=key, reference_trace_px=45., fit_direction_interval_degrees=angle,
                   physical_position_offset_px=Span.exact(0.), physical_line_region=region,
                   effective_physical_line_region=region, sequence_connection_constraint=None)
        binding = Row(observation_id=key, use=Use.PHASE_ANCHOR, full_position_interval_px=narrow, line_evidence=line)
        roles = (None, None, binding, None, None, None, None, None)
        raw = divider.roles.positions_by_transition
        raw.update({p: (t, narrow) for p, t in zip(peaks, self.traces, strict=True)})
        def fit(span):
            return Row(template=self.template, adjacency_relations=(), role_bindings=roles,
                       pitch_fit=Row(frame_width_px=self.template.frame_width_px, pitch_interval_px=self.template.pitch_px),
                       model_full_role_intervals_px=(Span(0., 800.),)*2+(span,)+(Span(0., 800.),)*5)
        def check(*fits, limit=200000):
            return refute_interior_pair(divider, fits, {key: edge}, 11, limit)
        conflict, cost = check(fit(narrow))
        self.assertEqual(conflict.role_index, 2)
        self.assertIsNone(check(fit(narrow), limit=cost-1)[0])
        self.assertIsNone(check(fit(narrow), fit(Span(99., 191.)))[0])
        raw[peaks[0]] = (5, Span(100., 180.))
        self.assertIsNone(check(fit(narrow))[0])
        del raw[peaks[0]]
        self.assertIsNone(check(fit(narrow))[0])


class InteriorRimTest(unittest.TestCase):
    def test_first_mixed_bin_needs_a_second_full_three_channel_increase(self):
        plan = _Rim((5, 11, 1), 100, 400, (65535,)*3, measure_first_rise=True)
        pixels = np.full((100, 11, 3), 65535, dtype=np.uint16)
        pixels[30:45] = 1000
        pixels[45] = (4000, 4000, 1000+NATIVE_CODE-1)
        pixels[46:] = 18000
        def measure(p):
            return _first_shoulder(pixels, 5, (np.array([[1., 0., 0., -1100.]]),), p, np.full(3, 63500.))
        self.assertIsNone(measure(replace(plan, measure_first_rise=False)))
        value = measure(plan)
        self.assertEqual(value[1], 45)
        self.assertTrue(value[2].contains(46.))
        pixels[45, :, 2] = 999
        self.assertIsNone(measure(plan))
        pixels[45, :, 2] = 1200
        pixels[46, :, 1] = 4001
        self.assertIsNone(measure(plan))

    def test_new_pairs_cannot_replace_missing_endpoints_or_disagree_with_single_sides(self):
        def ray(x, bottom=True, top=100.):
            return Row(trace=x, top=Row(contact=Row(position_px=Span.exact(top)), budget_limited=False),
                       bottom=Row(contact=Row(position_px=Span.exact(400.)) if bottom else None, budget_limited=False))
        plan = _Rim((5, 11, 1), 120, 500)
        template = Row(frame_height_px=Span(280., 320.))
        group = tuple(ray(x, x != 300) for x in range(0, 900, 100))
        traces = _gap_traces(group, 11)
        self.assertTrue(traces)
        extra = tuple(ray(t) for t in traces)
        def height(rows):
            return _physical_cell_rim_height(rows, extra, template, plan, require_unpaired_consistency=True)
        self.assertTrue(height(group).contains(300.))
        self.assertFalse(_gap_traces((ray(0, False), *group[1:]), 11))
        self.assertIsNone(height((*group[:3], ray(300, False, 150.), *group[4:])))
        self.assertIsNone(_physical_cell_rim_height(group, extra[:1], template, plan,
                                                  require_unpaired_consistency=True))
