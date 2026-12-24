from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from tools.tests.template_test_support import placement_compose, placement_cross, placement_sequence, placement_template
from x5crop.domain import Box, FiniteInterval as Span, ObservationId as Id, WorkspaceExtent
from x5crop.formats import FramePhysicalSpec
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.sequence_connection_model import SequenceConnectionBasis, SequenceConnectionConstraint
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_tapered_scan import (
    ThroughStockColumns, _column_ranges, _through_stock, measure_tapered_scan,
)
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.template_output import _output_footprint_from_geometry, joint_placement_envelope
from x5crop.detection.photo_geometry.template_strip_output import (
    measured_strip_windows, strip_history_bounds, strip_original_placement, strip_witnesses_covered,
)


class ConnectedScanTest(unittest.TestCase):
    def setUp(self):
        self.a = np.full((640, 180, 3), 60000, dtype=np.uint16)
        self.a[50:590, 35:145] = 1000
        self.ends = tuple(Row(high=bool(k), edge_id=Id(f'end:{k}'), face=Row(stock=Box(87, y, 94, y+11)))
                          for k, y in enumerate((50, 579)))
        side = Row(prefix_depth=30, outer_depths=(35, 40),
                   outward_rgb_minimum=(59000,)*3, outward_rgb_maximum=(61000,)*3)
        self.walls = tuple(Row(first=start, sides=(side, side), material=np.ones((10, 180), dtype=bool))
                           for start in (290, 442))
        self.query = Row(lane_id='l', boundary_axis=BoundaryAxis.X, trace_positions_px=(55, 90, 125))
        self.template = Row(count=4, direction=1, frame_width_px=Span(95., 140.))
        self.rim = Row(measured_height_px=Span(96., 109.), observation_ids=(Id('t'), Id('b')))
        self.partial = Row(ordinal=1, shared=Span(178., 220.))
        self.parts = Row(compartments=tuple(Row(ordinal=k, source_normal_extent_px=Span(a, b))
                         for k, (a, b) in enumerate(((-.5, 220.), (178., 290.), (299., 442.), (451., 639.5)), 1)))

    def measure(self, replay=None, limit=10**8):
        budget = NativeCompartmentBudget('s', 'l', available_value_visits=limit, persistent_input_bytes=0,
                                         maximum_temporary_bytes=10**9)
        read = measure_tapered_scan(self.a if replay is None else None, (640, 180), self.query, self.template,
                                    self.walls, self.rim, self.ends, self.partial, self.parts, (8, 16, 3), budget, replay)
        return read, budget.steps

    def test_full_prefix_coverage_replay_and_complete_source_charge(self):
        read, steps = self.measure()
        self.assertEqual(len(read.borders), 4)
        self.assertEqual(read.protection.intervals[0], (Span(46.5, 220.), Span(31.5, 147.5)))
        self.assertEqual(read.protection.intervals[-1][0], Span(451., 592.5))
        self.assertEqual(self.measure(read), (read, steps))
        self.assertIsNone(self.measure(limit=steps[0].value_visit_bound-1)[0])
        with self.assertRaisesRegex(ValueError, 'border'):
            self.measure(replace(read, borders=read.borders[:2]))
        with self.assertRaisesRegex(ValueError, 'partial gap'):
            replace(read.protection, shared=Span(177., 220.))
        self.a[150, 29, 1] = 47000
        self.assertEqual(self.measure()[0].protection.intervals[0][1].minimum, 25.5)
        self.assertEqual(self.measure(read)[0], read)

    def test_a_narrow_connected_run_survives_but_a_break_or_second_component_does_not(self):
        # Three dark sites at a bright exposure. Losing even one site
        # breaks the support. Other rows cannot fill the missing pixel.
        self.a[150:185, 38:80] = 60000
        self.assertIsNotNone(self.measure()[0].protection)
        self.a[165, 37] = 60000
        self.assertIsNone(self.measure()[0].protection)
        self.a[165, 37] = 1000
        self.a[50:590, 38:41] = 60000
        self.a[50:590, 41:49] = 1000
        self.assertIsNone(self.measure()[0].protection)

    def test_profiles_keep_both_sides_and_any_column_reachable_by_a_fixed_window(self):
        scan = self.measure()[0].protection
        self.assertEqual(scan.column_ranges[0], scan.column_ranges[1])
        first, past = scan.column_ranges[2]
        self.assertLess(first, scan.intervals[2][0].minimum)
        self.assertGreater(past, scan.intervals[2][0].maximum)
        self.a[past-1, 29, 2] = 47000
        self.a[first, -30, 0] = 47000
        self.a[150, 28, 1] = 47000
        read, steps = self.measure()
        self.assertEqual(self.measure(read), (read, steps))
        changed = read.protection
        self.assertEqual([y.minimum for _, y in changed.intervals[:2]], [24.5, 24.5])
        self.assertEqual(changed.intervals[2][1], Span(25.5, 153.5))
        with self.assertRaises(ValueError):
            replace(changed, column_ranges=scan.column_ranges[:2]+((first+1, past),)+scan.column_ranges[3:])
        with self.assertRaises(ValueError):
            replace(changed, intervals=(scan.intervals[0], *changed.intervals[1:]))
        windows = [Row(required_source_footprint=((a-.5, 1.), (b-.5, 100.)),
                       fixed_size=Row(maximum_width_px=scan.maximum_width_px)) for a, b in scan.column_ranges]
        self.assertTrue(scan.covers_windows(windows))
        windows[2].required_source_footprint = ((first-.51, 30.),)
        self.assertFalse(scan.covers_windows(windows))
        self.assertFalse(replace(scan, width_axis=BoundaryAxis.Y).covers_windows(windows))
        self.assertFalse(scan.covers_windows(windows[:-1]))

    def test_window_union_includes_half_pixel_ties_and_never_trims_an_oversized_span(self):
        spans = (Span(1., 2.), Span(1.5, 5.), Span(20.5, 22.5), Span(33., 47.))
        self.assertEqual(_column_ranges(spans, 1, 50, 6.), ((0, 9), (0, 9), (16, 28), (33, 48)))

    def test_height_uses_one_measurement_in_both_directions_and_keeps_every_original_vertex(self):
        template = placement_template(count=4)
        p = placement_compose(template, placement_sequence(template), placement_cross(template),
                              lane_id='l', frame_spec=FramePhysicalSpec(10., 24., 2.))
        projection = project_format_placement(p)
        originals = tuple(_output_footprint_from_geometry(p, projection, frame=frame,
            envelope=joint_placement_envelope(p, projection, frame.lane_ordinal), source_extent=WorkspaceExtent(640, 360),
            authority=Box(0, 0, 640, 360), authority_profile_id='full') for frame in p.frames)
        scan = self.measure()[0].protection
        for height in (Span(241., 243.), Span(237., 239.)):
            read = replace(scan, source_shape=(640, 360), height=height,
                           intervals=tuple((x, Span(3., 303.)) for x, _ in scan.intervals))
            measured, rows = measured_strip_windows(read, p, originals)
            self.assertEqual(len(rows), len(originals))
            self.assertEqual(measured.source_scan_geometry.width_state, p.source_scan_geometry.width_state)
            self.assertAlmostEqual(rows[0].fixed_size.frame_height_px, height.center)
            self.assertEqual(strip_original_placement(read, measured, Row(output_source_geometry=p.source_scan_geometry)), p)
            for before, after in zip(originals, rows, strict=True):
                self.assertEqual(after.mandatory_source_footprint, before.mandatory_source_footprint)
                self.assertEqual(after.boundary_protections, before.boundary_protections)
                self.assertEqual(after.envelope, before.envelope)
            self.assertFalse(measured_strip_windows(read, measured, rows)[1])
            with self.assertRaises(ValueError):
                measured_strip_windows(read, p, originals, replay_source=p.source_scan_geometry)

    def test_every_wall_row_and_both_registered_ends_must_be_attached(self):
        self.walls[1].material[4, 35:48] = False
        self.assertIsNone(self.measure()[0].protection)
        self.walls[1].material[4, 35:48] = True
        self.ends[-1].face.stock = Box(87, 590, 94, 601)
        self.assertIsNone(self.measure()[0].protection)
        self.rim.measured_height_px = None
        self.assertIsNone(self.measure()[0])

    def test_unassigned_cells_require_both_windows(self):
        read, _ = self.measure()
        scan = read.protection
        partial = Row(face_order=(1, 'a', 'b'), scan=read, chains=(), flanks=(), wall_scenes=())
        roles = Row(original_witnesses=[(Box(50, 189, 63, 212), 0)])
        divider = Row(partition=Row(unassigned=(Row(witness_index=0, intersected_ordinals=(1, 2)),)),
                      roles=roles, connected_optical=Row(tapered_stock=partial))
        self.assertTrue(strip_witnesses_covered(scan, divider))
        roles.original_witnesses[0] = Box(50, 175, 63, 212), 0
        self.assertFalse(strip_witnesses_covered(scan, divider))

    def test_a_hole_anywhere_in_a_column_keeps_its_whole_pixel_footprint(self):
        material = np.ones((15, 100), dtype=bool)
        wall = Row(first=20, material=material, support=Span(19.5, 34.5), original_stock_columns=(5, 95))
        def observe():
            return _through_stock(wall, (10, 50, 90))
        self.assertEqual(observe().prediction_guard(27., 4, True), Span(23., 27.5))
        self.assertEqual(observe().prediction_guard(27.5, 4, False), Span(26.5, 31.5))
        material[9, 88] = material[5, 1] = False
        self.assertEqual(observe().prediction_guard(27., 4, True), Span(23., 29.5))
        self.assertEqual(observe().prediction_guard(27., 4, False), Span(24.5, 31.))
        material[11, 0] = False
        self.assertIsNone(observe().prediction_guard(27., 4, True))
        material[8, 99] = False
        self.assertIsNone(observe().prediction_guard(27.5, 4, False))
        self.assertIsNone(observe().prediction_guard(23., 4, True))
        wall.original_stock_columns = (10, 90)
        self.assertIsNone(observe())
        with self.assertRaises(ValueError):
            ThroughStockColumns(0, "10?")

    def test_partial_gap_cannot_inherit_another_walls_stock(self):
        for wall in self.walls:
            wall.original_stock_columns = (35, 145)
            wall.support = Span(wall.first-.5, wall.first+len(wall.material)-.5)
        read, steps = self.measure()
        columns = read.protection.through_stock
        self.assertIsNone(columns[0])
        self.assertEqual(columns[1].first, 290)
        self.assertEqual(self.measure(read), (read, steps))
        with self.assertRaises(ValueError):
            replace(read.protection, through_stock=tuple(reversed(columns)))
        self.walls[0].material[4, 90] = False
        self.assertNotEqual(self.measure()[0].protection.through_stock, columns)

    def test_dense_guard_keeps_the_parent_tilt_and_every_localization_tail(self):
        scan = self.measure()[0].protection
        edge = Id("native")
        parent = PhysicalLineRegion(90., ((215., -.1), (217., -.1), (217., .1), (215., .1)))
        traces = tuple(range(10, 171))
        spans = (Span(215., 217.),)*len(traces)
        connection = SequenceConnectionConstraint(edge, "query", (Id("point"),), parent, traces, spans,
            Span(212., 218.), SequenceConnectionBasis.CONNECTED_SIGNAL_ENCLOSURE, spans)

        def extent(read):
            line = Row(physical_line_region=parent, observation_id=edge, physical_position_offset_px=Span.exact(0.),
                       reference_trace_px=90., fit_direction_interval_degrees=Span.exact(0.),
                       sequence_connection_constraint=read, effective_physical_line_region=read.physical_line_region)
            binding = Row(line_evidence=line, observation_id=edge, canonical_position_px=216.,
                          full_position_interval_px=Span(212., 218.))
            fit = Row(template=self.template, role_bindings=(None, binding)+(None,)*6,
                      model_full_role_intervals_px=(Span.exact(216.),)*8)
            return strip_history_bounds(scan, (fit,), ())[0].maximum

        self.assertAlmostEqual(extent(connection), 217.+90.5*.1)
        tails = (*spans[:-1], Span(215., 227.))
        self.assertAlmostEqual(extent(replace(connection, localization_enclosure_intervals_px=tails)), 227.+scan.guard)
        self.assertAlmostEqual(extent(replace(connection, position_protection_interval_px=Span(209., 228.))),
                               228.+scan.guard)

    def test_measurement_kernel_follows_visible_film_but_full_tilt_and_distant_sites_survive(self):
        scan = self.measure()[0].protection
        edge = Id("connected")
        parent = PhysicalLineRegion(90., ((216., .1),))

        def extent(start):
            traces = tuple(range(start, 101))
            spans = tuple(Span.exact(216.+(t-90.)*.1) for t in traces)
            connection = SequenceConnectionConstraint(edge, "query", (Id("point"),), parent, traces, spans,
                Span(210., 217.), SequenceConnectionBasis.CONNECTED_SIGNAL_ENCLOSURE, spans)
            line = Row(physical_line_region=parent, observation_id=edge, physical_position_offset_px=Span.exact(0.),
                       reference_trace_px=90., fit_direction_interval_degrees=Span.exact(0.),
                       sequence_connection_constraint=connection, effective_physical_line_region=parent)
            binding = Row(line_evidence=line, observation_id=edge, canonical_position_px=216.,
                          full_position_interval_px=Span(210., 217.))
            fit = Row(template=self.template, role_bindings=(None, binding)+(None,)*6,
                      model_full_role_intervals_px=(Span.exact(216.),)*8)
            return strip_history_bounds(scan, (fit,), ())[0].maximum

        self.assertAlmostEqual(extent(32), 216.+(147.5-90.)*.1+scan.guard)
        self.assertAlmostEqual(extent(31), 216.+(179.5-90.)*.1+scan.guard)

    def test_original_tilt_and_old_binding_survive_the_loss_of_a_terminal(self):
        scan = self.measure()[0].protection
        edge = Id('native')
        line = Row(physical_line_region=PhysicalLineRegion(90., ((216., .05),)), observation_id=edge,
                   physical_position_offset_px=Span.exact(0.), reference_trace_px=90.,
                   fit_direction_interval_degrees=Span.exact(0.), sequence_connection_constraint=None)
        binding = Row(line_evidence=line, observation_id=edge, canonical_position_px=216.,
                      full_position_interval_px=Span(212., 218.))
        old = Row(template=self.template, role_bindings=(None, binding)+(None,)*6,
                  model_full_role_intervals_px=(Span.exact(216.),)*8)
        final = Row(template=self.template, role_bindings=(None,)*8,
                    model_full_role_intervals_px=(Span.exact(216.),)*8)
        self.assertAlmostEqual(strip_history_bounds(scan, (old, final), ())[0].maximum, 216.+89.5*.05+4)
        binding.canonical_position_px = 230.
        self.assertFalse(strip_history_bounds(scan, (old, final), ()))
        binding.canonical_position_px = 216.
        old.model_full_role_intervals_px = (Span(-50., 800.),)*8
        self.assertFalse(strip_history_bounds(scan, (old, final), ()))
