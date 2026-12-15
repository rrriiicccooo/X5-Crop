"""Terminal protection needs matching exact wall joins and complete exterior prefixes."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_divider_ordinal import DividerOrdinalMeasurement
from x5crop.detection.photo_geometry.native_guarded_divider_width import guarded_wall_key
from x5crop.detection.photo_geometry.native_guarded_scene_rays import (
    _complete_separation, _read_scene_ray, _separation_index,
)
from x5crop.detection.photo_geometry.native_terminal_partition_coverage import (
    _observe, _plans, measure_terminal_coverage,
)


class TerminalPartitionCoverageTest(unittest.TestCase):
    def setUp(self):
        self.shape = 240, 70
        self.palette = (61200, 63111, 64500)
        self.source = np.full((*self.shape, 3), 6144, dtype=np.uint16)
        self.source[:, :15] = self.palette
        self.source[:, -16:] = self.palette
        self.anchors = tuple(Row(trace_px=i, prefix_lengths=(15, 16), exterior_rgb=self.palette) for i in (76, 150))
        self.parts = Row(unassigned=(), compartments=tuple(Row(source_normal_extent_px=FiniteInterval(lo, hi))
            for lo, hi in ((-.5, 74.5), (77.5, 148.5), (151.5, 239.5))))
        self.ends = Row(attempts=tuple(Row(plan=Row(increasing=side, source_shape=self.shape), supported=True,
            full_exterior=Row(measured_front=(self.palette, x))) for side, x in ((False, 10.5), (True, 230.5))))

    def _plans(self):
        return _plans(self.shape, self.parts, self.ends, self.anchors, 3, 4)

    def test_all_columns_and_original_depths_define_bounds_not_the_anchor_average(self):
        plans = self._plans()
        self.assertEqual([plan.source_trace_interval for plan in plans], [(8, 77), (76, 151), (150, 234)])
        self.assertEqual(plans[0].protected_trace_interval_px, FiniteInterval(7.5, 74.5))
        self.assertEqual(plans[-1].protected_trace_interval_px, FiniteInterval(151.5, 233.5))
        self.source[145, 9, 2] -= 1
        masks, interval = _observe(self.source, plans[1], None)
        self.assertEqual(interval, FiniteInterval(4.5, 57.5))
        self.assertEqual(_observe(None, plans[1], masks), (masks, interval))
        with self.assertRaises(ValueError):
            _observe(None, plans[1], (masks[0][:-1], masks[1]))
        self.source[150, 10, 2] -= 1
        self.assertIsNone(_observe(self.source, plans[1], None)[1])

    def test_missing_endpoint_wall_palette_or_scene_ownership_never_proves_an_exterior(self):
        self.parts.unassigned = (1,)
        self.assertFalse(self._plans())
        self.parts.unassigned = ()
        self.ends.attempts[1].supported = False
        self.assertFalse(self._plans())
        self.ends.attempts[1].supported = True
        self.anchors[1].trace_px = 102
        self.assertFalse(self._plans())
        self.anchors[1].trace_px = 150
        self.anchors[1].exterior_rgb = (61200, 63111, 64499)
        self.assertFalse(self._plans())

    def test_prepaid_complete_read_and_replay_or_no_measurement(self):
        def read(budget, replay=None):
            work = NativeCompartmentBudget('source', 'lane', available_value_visits=budget,
                                           persistent_input_bytes=0, maximum_temporary_bytes=10**7)
            scale = Row(maximum=60.)
            query = Row(boundary_axis=BoundaryAxis.X, trace_axis_scale_px_per_mm=scale, boundary_axis_scale_px_per_mm=scale)
            result = measure_terminal_coverage(self.source if replay is None else None, self.shape, query,
                self.parts, self.ends, self.anchors, work, replay=replay)
            return result, sum(s.value_visit_bound for s in work.steps)
        proof, units = read(10**7)
        self.assertEqual(len(proof.intervals), 3)
        self.assertEqual(read(units, proof), (proof, units))
        self.assertIsNone(read(units-1)[0])
        with self.assertRaises(ValueError):
            read(units, replace(proof, masks=proof.masks[:-1]))

    def test_facet_screen_preserves_the_exhaustive_original_and_two_median_checks(self):
        random = np.random.default_rng(225)
        planes = tuple(np.concatenate((np.c_[np.eye(3), np.full(3, -top)],
                                       np.c_[-np.eye(3), np.full(3, 1000)])) for top in (2100, 2400, 2700))
        exterior = np.array([62000, 62500, 61200])
        rows = [random.integers(0, 4800, size=(18, 3), dtype=np.uint16) for _ in range(64)]
        rows.extend(np.full((18, 3), x, dtype=np.uint16) for x in (0, 3214, 3215, 6000, 65535))
        rows.append(rows[0][:2])
        rows.append(np.tile(np.array([[0, 4000, 0], [4000, 0, 4000]], dtype=np.uint16), (9, 1)))
        expected = [_read_scene_ray(rgb, planes, exterior, 4, 9) for rgb in rows]
        supported, pending, visits = _separation_index(rows, planes, exterior, 4, 9)
        self.assertEqual(visits, sum(len(hull) * len(values) * 32 for hull, values, _ in pending))
        self.assertGreater(visits, 0)
        self.assertTrue(any(expected))
        self.assertFalse(expected[-1])
        self.assertEqual(_complete_separation(supported, pending).tolist(), expected)

    def test_end_projection_keeps_every_original_position_and_every_variant_in_its_own_compartment(self):
        positions = {1: FiniteInterval(15., 17.)}
        intervals = tuple((p.source_normal_extent_px, FiniteInterval(0., 70.)) for p in self.parts.compartments)
        proof = Row(terminal_aperture_ready=True, partition=self.parts,
                    connected_optical=Row(terminal_coverage=Row(intervals=intervals)),
                    roles=Row(direction=-1, raw_positions_for=lambda edge: positions),
                    width_evidence=Row(pairs=(None, Row(start_observation_id='b', end_observation_id='a'))))
        edges = {k: Row(transition_ids=(1,), full_position_interval_px=FiniteInterval(x, x+1),
                       effective_full_position_interval_px=FiniteInterval(x-1, x+2)) for k, x in [('a', 16.), ('b', 64.)]}
        template = Row(count=3, direction=-1)
        binding = Row(observation_id='b', full_position_interval_px=FiniteInterval(61., 66.))
        variants = (Row(template=template, role_bindings=(None,) * 6),
                    Row(template=template, role_bindings=(None,) * 4 + (binding, None)))

        def limits(ordinal=3):
            return DividerOrdinalMeasurement.terminal_output_limits(proof, variants, edges, ordinal)

        extent, required = limits()
        self.assertEqual(extent, intervals[0][0])
        self.assertIn(binding.full_position_interval_px, required)
        self.assertIsNone(limits(2))
        binding.observation_id = 'a'
        self.assertIsNone(limits())
        binding.observation_id = 'b'
        template.direction = 1
        self.assertIsNone(limits())
        template.direction = -1
        positions[1] = FiniteInterval(74., 74.6)
        self.assertIsNone(limits())
        positions.clear()
        self.assertIsNone(limits())

    def test_grid_requires_the_correct_signed_wall_and_lane_for_both_end_pairs(self):
        parts = tuple(Row(source_normal_extent_px=FiniteInterval(x, x+8.)) for x in (1., 12., 23., 34.))
        walls = tuple(guarded_wall_key('query', i) for i in range(3))
        pairs = (Row(end_evidence_group_id=walls[-1]), Row(start_evidence_group_id=walls[0]))
        width = Row(source_id='scan', lane_id='lane', pairs=pairs)
        optical = Row(terminal_width=Row(evidence=width), bounded_scene_read=object(), exact_exterior_anchors=walls)
        proof = Row(source_id='scan', lane_id='lane', query_id='query', width_evidence=width,
                    connected_optical=optical, partition=Row(compartments=parts, unassigned=()),
                    roles=Row(verified_terminal_scenes=(1,), direction=-1))
        binding = Row(full_position_interval_px=FiniteInterval(34., 35.))
        fit = Row(template=Row(count=4, direction=-1), role_bindings=(binding,) + (None,) * 7)

        def inputs():
            return DividerOrdinalMeasurement.terminal_grid_inputs(proof, fit)

        self.assertIs(inputs()[1], width)
        pairs[0].end_evidence_group_id = walls[1]
        self.assertEqual(inputs(), ((), None))
        pairs[0].end_evidence_group_id = walls[-1]
        width.lane_id = 'other'
        self.assertEqual(inputs(), ((), None))
        width.lane_id = 'lane'
        binding.full_position_interval_px = FiniteInterval(33.99, 35.)
        self.assertEqual(inputs(), ((), None))
