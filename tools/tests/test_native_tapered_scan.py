from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_tapered_scan import measure_tapered_scan
from x5crop.detection.photo_geometry.template_strip_output import strip_history_bounds, strip_witnesses_covered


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
