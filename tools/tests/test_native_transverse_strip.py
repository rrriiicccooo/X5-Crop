"""A transverse donor can schedule a new read, never stand in for either photo."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import NATIVE_CODE
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_interior_pair_conflict import (
    TransverseCellConflict, _misses_cell, refute_transverse_cell,
)
from x5crop.detection.photo_geometry.native_transverse_strip import (
    _matched_limits, _paired_shoulders, interleaved_shoulders, matched_region_cell,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse as Use


class TransverseDonorTest(unittest.TestCase):
    def test_midpoints_need_original_support_in_each_region_and_exact_replay(self):
        traces = (10, 40, 70, 100, 130, 160, 190)
        scale = Row(maximum=40.)
        query = Row(trace_positions_px=traces, boundary_axis_scale_px_per_mm=scale, trace_axis_scale_px_per_mm=scale)
        template = Row(frame_width_px=Span(100., 120.))
        colors = np.full((len(traces), 3), 1000, np.uint16)
        donor = Row(normal_windows=tuple((t, 116, 124) for t in traces))
        pixels = np.full((240, 201, 3), 1000, np.uint16)
        pixels[44:84] = pixels[156:196] = 3000
        rows = np.full((len(traces), 120, 3), 2000, '<u4')
        rows[[0, 3, 6], 22:42] = rows[[0, 3, 6], 78:98] = 6000
        def measure(source, saved=None, limit=10**8):
            work = NativeCompartmentBudget('scan', 'lane', available_value_visits=limit,
                persistent_input_bytes=0, maximum_temporary_bytes=10**8)
            result = interleaved_shoulders(source, query, template, donor, colors, ((0, 120),),
                                          rows.tobytes().hex(), 16., work, saved)
            return result, work
        result, paid = measure(pixels)
        self.assertEqual(len(result.shoulders), 9)
        replay, checked = measure(None, result)
        self.assertEqual((replay, checked.steps), (result, paid.steps))
        self.assertIsNone(measure(pixels, limit=paid.steps[0].value_visit_bound-1)[0])
        self.assertIsNone(measure(None, replace(result, midpoint_medians_hex='ff'))[0])
        self.assertIsNone(measure(None, replace(result, midpoint_medians_hex='f'*len(result.midpoint_medians_hex)))[0])
        rows[3] = 2000
        self.assertIsNone(measure(pixels)[0])
        self.assertIsNone(measure(None, result)[0])

    def test_both_full_shoulders_must_be_on_the_same_traces_and_beyond_the_gap(self):
        traces = tuple(range(6))
        colors = np.array(((900, 800, 910), (1000, 1000, 1000)), np.uint16)
        rows = np.full((6, 60, 3), 2000, np.uint32)
        def measure():
            return _paired_shoulders(traces, rows, 5, 2, 68, 72, 40, 8, 7, colors)
        rows[:, 21:25] = rows[:, 35:39] = 3000
        result = measure()
        self.assertEqual(tuple(r.trace for r in result), traces)
        self.assertEqual((result[0].left_start, result[0].right_start, result[0].length), (52, 80, 8))
        with self.assertRaises(ValueError):
            replace(result[0], right_start=60)
        rows[0, 24, 1] = 2*(1000+NATIVE_CODE)
        rows[0, 25:30] = 3000
        self.assertFalse(measure())
        rows[0, 24, 1] = 3000
        rows[1, 29, 0] = 3000
        self.assertFalse(measure())
        rows[1, 29, 0] = 2000
        rows[0::2, 21:25] = rows[1::2, 35:39] = 2000
        self.assertFalse(measure())

    def test_both_offsets_and_all_traces_in_the_reference_contribute_to_the_limit(self):
        pixels = np.full((4, 40, 3), 1000, np.uint16)
        pixels[:2, 4:11, 0] = 5000
        pixels[2:, 24:31, 1] = 6000
        windows = ((7, 50, 54), (27, 50, 54))
        limits = _matched_limits(windows, pixels, 50, 1, 3)
        self.assertTrue(np.all(limits == np.array((5000, 6000, 1000))+2*NATIVE_CODE))
        self.assertIsNone(_matched_limits(((2, 50, 54),), pixels, 50, 1, 3))
        self.assertIsNone(_matched_limits(((7, 50, 52),), pixels, 50, 1, 3))

    def test_only_one_deficient_region_and_its_first_original_cell_can_be_measured(self):
        traces = (5, 15, 25)
        query = Row(trace_positions_px=traces, trace_axis_scale_px_per_mm=Span.exact(12.))
        source = np.full((50, 31, 3), 1000, np.uint16)
        source[20:23] = source[25:28] = (3000, 4000, 1000)
        stock = Row(normal_windows=tuple((t, 5, 9) for t in traces))
        context = stock, ((4, 10),), (_rgb_bytes(source[4:10]),), source.shape[:2], np.full(3, 65000)
        boxes = (Box(4, 20, 7, 23), Box(4, 25, 7, 28), Box(14, 20, 17, 23), Box(24, 20, 27, 23))
        cells = tuple((Id(str(i)), b) for i, b in enumerate(boxes))
        part = Row(ordinal=2, witness_indices=(0, 1, 2, 3))
        geometry = Row(compartments=(part,))
        colors = tuple((b, key, (3000., 4000., 1000.)) for key, b in cells)
        observed = tuple((b, j-1, key) for j, (key, b) in enumerate(cells) if j >= 2)
        def read(image, present=observed, saved=None, limit=10**7):
            work = NativeCompartmentBudget('scan', 'lane', available_value_visits=limit,
                maximum_temporary_bytes=10**7, persistent_input_bytes=0)
            return matched_region_cell(image, query, geometry, cells, part.witness_indices, colors,
                                       present, context, work, saved)
        cell = read(source)
        self.assertEqual((cell.region, cell.index, cell.parent), (0, 0, Id('0')))
        self.assertEqual(read(None, saved=cell), cell)
        self.assertIsNone(read(source, observed[:1]))
        self.assertIsNone(read(source, limit=1))
        self.assertIsNone(read(None))
        with self.assertRaises(ValueError):
            read(None, saved=replace(cell, original_rgb_hex='0'*len(cell.original_rgb_hex)))
        # The second site would pass. A failure at the first must stop the read.
        source[20:23, 3:5, 0] = source[20:23, 6:8, 0] = 1000
        source[20:23, 4, 0] = 3000
        source[20, 4, 0] = 1000
        self.assertIsNone(read(source))


class TransverseCellTest(unittest.TestCase):
    def test_only_disjoint_full_spans_exclude_in_both_directions(self):
        box = Box(1, 100, 4, 124)
        for i, direction in ((0, 1), (1, -1)):
            for index, lo, hi in ((i, -4.5, 127.5), (1-i, 95.5, 227.5)):
                def misses(x):
                    return _misses_cell(index, direction, box, Span.exact(x), 100., 2)
                self.assertFalse(misses(lo-1e-8))
                self.assertFalse(misses(hi+1e-8))
                self.assertTrue(misses(lo-1.))
                self.assertTrue(misses(hi+1.))
        with self.assertRaises(ValueError):
            TransverseCellConflict(0, 1, Id('edge'), Id('photo'), box, Span.exact(100.), 100., 2)

    def test_preserve_every_version_raw_peak_and_position_offset(self):
        traces = tuple(range(5, 90, 10))
        key = Id('edge')
        peaks = tuple(Id(f'peak:{t}') for t in traces)
        narrow, angle = Span(189., 191.), Span(-1., 1.)
        region = PhysicalLineRegion(45., ((189., -.01), (191., .01)))
        edge = Row(observation_id=key, reference_trace_px=45., full_position_interval_px=narrow,
                   effective_full_position_interval_px=narrow, full_direction_interval_degrees=angle,
                   transition_ids=peaks, trace_coordinates_px=traces, measurement_basis=Basis.DIRECT_TRACE,
                   physical_line_region=region, sequence_connection_constraint=None, position_protection_interval_px=None)
        line = Row(observation_id=key, reference_trace_px=45., fit_direction_interval_degrees=angle,
                   physical_position_offset_px=Span.exact(0.), physical_line_region=region,
                   effective_physical_line_region=region, sequence_connection_constraint=None)
        binding = Row(observation_id=key, use=Use.PHASE_ANCHOR, full_position_interval_px=narrow, line_evidence=line)
        template = Row(direction=1, count=3, frame_width_px=Span(280., 320.))
        def fit(position, anchor=binding):
            return Row(template=template, role_bindings=(None, None, anchor, None, None, None),
                       pitch_fit=Row(frame_width_px=template.frame_width_px),
                       model_full_role_intervals_px=(narrow, narrow, position, narrow, narrow, narrow))
        raw = {p: (t, narrow) for p, t in zip(peaks, traces, strict=True)}
        chains = tuple(tuple(Row(cell=Box(t, y, t+3, y+10), scene_parent_id=Id(f'{t}:{y}'))
                             for y in (10, 660, 1100)) for t in (5, 25))
        optical = Row(transverse_shoulders=(1,), sustained_stock=Row(chains=chains))
        roles = Row(compartments=(Row(original_trace_bounds=traces),)*3, direction=1, positions_by_transition=raw)
        divider = Row(connected_optical=optical, direction=1, source_shape=(1200, 91), roles=roles)
        def measure(*members, limit=10**7):
            return refute_transverse_cell(divider, members, {key: edge}, 11, limit)
        member = fit(narrow)
        result, cost = measure(member)
        self.assertEqual((result.role_index, result.observation_id, result.scene_id), (2, key, Id('5:660')))
        divider.connected_optical = Row(transverse_shoulders=(), interleaved_chains=chains)
        self.assertEqual(measure(member), (result, cost))
        taper = Row(chains=chains, flanks=((), (), ()), wall_scenes=())
        divider.connected_optical.tapered_stock = taper
        extra, charge = measure(member)
        self.assertEqual(extra, result)
        self.assertGreater(charge, cost)
        self.assertIsNone(measure(member, limit=charge-1)[0])
        taper.chains = chains[:1]
        self.assertIsNone(measure(member)[0])
        divider.connected_optical.tapered_stock = None
        divider.connected_optical.interleaved_chains = chains[:1]
        self.assertIsNone(measure(member)[0])
        divider.connected_optical.interleaved_chains = chains
        self.assertIsNone(measure(member, limit=cost-1)[0])
        self.assertIsNone(measure(member, fit(Span(180., 500.)))[0])
        self.assertIsNone(measure(member, fit(narrow, None))[0])
        line.physical_position_offset_px = Span(0., 200.)
        self.assertIsNone(measure(member)[0])
        line.physical_position_offset_px = Span.exact(0.)
        raw[peaks[0]] = (5, Span(190., 425.))
        self.assertIsNone(measure(member)[0])
        del raw[peaks[0]]
        self.assertIsNone(measure(member)[0])
