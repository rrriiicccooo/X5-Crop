"""Scanner exteriors can veto a positive H measurement but supply no replacement edge."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import FiniteInterval as Span
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_scan_rail_height import (
    global_scan_rail_witness, measure_scan_rails, scanner_pair_matches,
)
from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence


def budget(visits=10**8):
    return NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                   persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class ScannerContactTest(unittest.TestCase):
    def setUp(self):
        self.traces = (32, 48, 64)
        self.rails = Row(plan=Row(kernels=(4, 8, 2), cell_count=6, cell_stride=16, source_normal_length=144,
                                  row_counts=(48, 48)))
        self.depths = (np.full(6, 20), np.full(6, 24))
        self.bounds = (None, Row(first_complete_end=28, last_complete_start=68), None)
        self.planes = np.column_stack((np.vstack((np.eye(3), -np.eye(3))),
                                       np.array([-3100.]*3 + [2900.]*3)))
        self.source = np.full((100, 144, 3), 65535, dtype=np.uint16)
        self.source[:, 20:120] = 3000
        self.source[:, 30:114] = 17000

    def measure(self, *, work=None, replay=None, traces=None):
        return measure_scan_rails(self.source if replay is None else None, self.rails, self.depths, self.bounds,
            self.traces if traces is None else traces, self.planes, work or budget(), replay=replay)

    def test_replay_reads_both_sides_and_requires_resolved_global_scope(self):
        work = budget()
        read = self.measure(work=work)
        self.assertEqual(read.witness.contacts, tuple((t, 19.5, 119.5) for t in self.traces))
        self.assertEqual(read.witness.wide_sides, (True, False))
        divider = Row(connected_optical=Row(scan_rail_height=read))
        self.assertIsNone(global_scan_rail_witness(divider, False))
        self.assertEqual(global_scan_rail_witness(divider, True), read.witness)
        replay_work = budget()
        self.assertEqual(self.measure(work=replay_work, replay=read), read)
        self.assertEqual(work.steps, replay_work.steps)
        with self.assertRaises(ValueError):
            self.measure(replay=replace(read, original_rgb_hex=read.original_rgb_hex[:-4]))
        changed = replace(read, original_rgb_hex='0000' * (len(read.original_rgb_hex)//4))
        self.assertIsNone(self.measure(replay=changed).witness)
        self.assertIsNone(self.measure(work=budget(work.steps[0].value_visit_bound)))

    def test_every_interior_region_and_both_scheduled_contacts_are_required(self):
        self.assertIsNone(self.measure(traces=(32, 34, 64)))
        self.assertIsNone(self.measure(traces=(32, 48, 64, 64)))
        self.bounds = (*self.bounds[:-1], Row(first_complete_end=70, last_complete_start=99), None)
        self.assertIsNone(self.measure())
        self.assertIsNone(self.measure(traces=(32, 48, 64, 71, 85, 96)))
        self.bounds = (*self.bounds[:2], None)
        self.depths[1][3] = 48
        self.assertIsNone(self.measure())
        self.depths[1][3] = 25
        self.assertIsNone(self.measure().witness)
        self.depths[1][3] = 24
        self.source[48, 125, 0] = 50000
        self.assertIsNone(self.measure().witness)

    def test_flank_must_continue_on_one_side_and_survive_unsmoothed_material_checks(self):
        self.source[48, 27:29] = 17000
        self.assertIsNone(self.measure().witness)
        self.source[48, 110:114] = 3000
        self.assertIsNone(self.measure().witness)
        self.source[:, 110:114] = 3000
        self.assertEqual(self.measure().witness.wide_sides, (False, True))
        self.source[64, 22:26] = 17000
        self.assertIsNone(self.measure().witness)

    def test_raw_intervals_must_bind_the_same_contact_and_exclude_the_material_rim(self):
        witness = self.measure().witness
        def binding(role, interval):
            return Row(role=role, evidence=CrossEvidence.DIRECT, role_authorized=True,
                       independent_support_region_count=3, trace_coordinates_px=self.traces,
                       trace_position_intervals_px=(interval,)*3)

        low = binding(BoundaryRole.TOP, Span(17., 23.))
        high = binding(BoundaryRole.BOTTOM, Span(115., 125.))
        fit = Row(direct_bindings=(low, high), conditional_family_ids=(), height_compatibility_px=Span(96., 102.))
        self.assertTrue(scanner_pair_matches(fit, witness))
        self.assertFalse(scanner_pair_matches(fit, None))
        fit.height_compatibility_px = Span(94., 102.)
        self.assertFalse(scanner_pair_matches(fit, witness))
        fit.height_compatibility_px = Span(96., 102.)
        for name, value in (
            ('role_authorized', False), ('trace_coordinates_px', (32, 50, 64)),
            ('trace_position_intervals_px', (Span(18., 27.5),)*3),
            ('trace_position_intervals_px', (Span(21., 23.),)*3),
            ('independent_support_region_count', 2),
        ):
            with self.subTest(name=name, value=value):
                old = getattr(low, name)
                setattr(low, name, value)
                self.assertFalse(scanner_pair_matches(fit, witness))
                setattr(low, name, old)
