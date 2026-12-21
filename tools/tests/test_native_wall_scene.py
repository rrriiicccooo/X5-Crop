"""Only a continuous extension ending in a new textured cell can challenge an original edge."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_interior_pair_conflict import refute_transverse_cell
from x5crop.detection.photo_geometry.native_wall_scene import _distinct_reads, _wall_sites, measure_wall_scenes
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse as Use


class WallSceneTest(unittest.TestCase):
    def setUp(self):
        self.source = np.full((380, 41, 3), 9000, dtype=np.uint16)
        for x in (136, 160, 208, 232):
            self.source[x+4:x+12, 9:17] = 32000
        self.gap = Row(cores=((100, 120), (264, 280)), ordinal=1)
        self.traces = (2, 14, 30)
        self.rays = tuple(GuardedSceneRay(3, 12, Id(f'frame:{x}'), Box(5, x, 21, x+16), 1,
            _rgb_bytes(self.source[x:x+16, 12]), True) for x in (160, 208))

    def measure(self, saved=None, visits=10**8):
        work = NativeCompartmentBudget('source', 'lane', available_value_visits=visits,
                                       persistent_input_bytes=0, maximum_temporary_bytes=10**8)
        batch = tuple((r.ordinal, r.trace, r.scene_parent_id, r.cell, r.region) for r in self.rays)
        samples = tuple(_rgb_bytes(self.source[r.cell.top:r.cell.bottom, 5:21]) for r in self.rays)
        planes = (np.array([[1., 0., 0., -1000.]]),)
        rails = (np.full(6, 50000), np.full(6, 65535), np.full(3, 51000), np.full(3, 52000))
        reads = measure_wall_scenes(self.source if saved is None else None, Row(trace_positions_px=self.traces),
            self.gap, (16, 32, 4), batch, samples, self.rays, (), planes, np.full(3, 1000), rails,
            work, 0, None if saved is None else Row(wall_scenes=saved))
        return reads, work.steps

    def test_both_sides_same_parent_replay_and_work_limit(self):
        reads, steps = self.measure()
        self.assertEqual([(r.trace, r.cell.top, r.verified) for r in reads[2]],
                         [(14, 136, True), (14, 232, True)])
        self.assertEqual(tuple(r.origin for r in reads[2]), self.rays)
        self.assertEqual(self.measure(reads), (reads, steps))
        self.assertFalse(self.measure(visits=sum(s.value_visit_bound for s in steps)-1)[0])
        with self.assertRaises(ValueError):
            self.measure(reads[:2])
        modified = replace(reads[2][0], rgb_hex='000000000000'+reads[2][0].rgb_hex[12:])
        altered = (*reads[:2], (modified, reads[2][1]), ())
        self.assertFalse(self.measure(altered)[0][2][0].verified)
        with self.assertRaises(ValueError):
            replace(modified, outside=self.rays[0].cell)

    def test_one_bad_pixel_in_intervening_strip_or_flat_tip_blocks_only_that_side(self):
        for level in (0, 65535):
            self.source[155, 5] = level
            self.assertEqual([r.verified for r in self.measure()[0][2]], [False, True])
        self.source[155, 5] = 9000
        self.source[232:248] = 9000
        self.assertEqual([r.verified for r in self.measure()[0][2]], [True, False])

    def test_texture_must_reach_the_actual_tip_on_both_axes(self):
        self.assertEqual([r.tip for r in self.measure()[0][2]], [None, None])
        self.source[137:139, 10:16] = 32000
        self.source[245:247, 10:16] = 32000
        rows, _ = self.measure()
        a, b = rows[2]
        self.assertEqual((a.tip, b.tip), (Box(5, 136, 21, 140), Box(5, 244, 21, 248)))
        self.assertEqual(self.measure(rows)[0], rows)
        with self.assertRaises(ValueError):
            replace(a, tip=Box(5, 137, 21, 141))
        with self.assertRaises(ValueError):
            replace(b, verified=False)
        self.source[137, 5] = 0
        self.assertIsNone(self.measure()[0][2][0].tip)

    def test_no_terminals_unmeasured_wall_reused_chain_or_missing_native_trace(self):
        sites = _wall_sites(self.gap, self.rays, set(), self.traces, 16)
        occupied = ((0, 0, None, Box(20, 155, 22, 161), 0),)
        self.assertEqual(tuple(_distinct_reads(sites, occupied)), sites[1:])
        for i in (1, 2, 4):
            self.assertFalse(_wall_sites(self.gap, [replace(r, ordinal=i) for r in self.rays],
                                         set(), self.traces, 16))
        for traces in ((2, 30), (10, 14, 30)):
            self.assertFalse(_wall_sites(self.gap, self.rays, set(), traces, 16))
        self.assertFalse(_wall_sites(self.gap, self.rays, {r.scene_parent_id for r in self.rays}, self.traces, 16))
        self.assertFalse(_wall_sites(self.gap, (replace(self.rays[0], cell=Box(5, 182, 21, 198)),),
                                     set(), self.traces, 16))

    def test_anchor_projection_keeps_all_variants_angular_veto_and_actual_raw_trace(self):
        reads, _ = self.measure()
        sites = ((), (), (reads[2][-1],), ())
        chains = tuple(tuple(Row(cell=Box(t, x, t+4, x+16), scene_parent_id=Id(f'{t}:{x}'))
            for x in (11, 84, 183, 301)) for t in (12, 19))
        taper = Row(chains=chains, flanks=((), (), (self.rays[1],), ()), wall_scenes=sites)
        edge_id, local_id = Id('original'), Id('aggregate')
        peaks = tuple(Id(f'p:{t}') for t in self.traces)
        span = Span(210., 212.)
        edge = Row(observation_id=edge_id, reference_trace_px=20., full_position_interval_px=span,
            effective_full_position_interval_px=span, full_direction_interval_degrees=Span(-1., 1.),
            transition_ids=peaks, trace_coordinates_px=self.traces, measurement_basis=Basis.DIRECT_TRACE,
            physical_line_region=PhysicalLineRegion(20., ((211., 0.),)), sequence_connection_constraint=None,
            position_protection_interval_px=None)
        local = Row(**{**vars(edge), 'measurement_basis': Basis.CROSS_HEIGHT_AGGREGATE,
                       'observation_id': local_id, 'transition_ids': (Id('non-native'),)})
        raw = {p: (t, span) for p, t in zip(peaks, self.traces, strict=True)}
        roles = Row(compartments=(Row(original_trace_bounds=self.traces),)*4, direction=1, positions_by_transition=raw)
        divider = Row(roles=roles, connected_optical=Row(tapered_stock=taper), source_shape=(380, 41), direction=1)
        binding = Row(observation_id=edge_id, use=Use.PHASE_ANCHOR, full_position_interval_px=span, line_evidence=None)
        other = Row(observation_id=local_id, use=Use.LOCAL_REFINEMENT, full_position_interval_px=span, line_evidence=None)

        def fit(extra, position=span):
            return Row(template=Row(count=4, direction=1, frame_width_px=Span(70., 120.)),
                       pitch_fit=Row(frame_width_px=Span(70., 120.)), adjacency_relations=(),
                       role_bindings=(extra, None, None, None, None, binding, None, None),
                       model_full_role_intervals_px=(position,)*8)

        def conflict(limit=10**7, current=None):
            return refute_transverse_cell(divider, (fit(None), current or fit(other)),
                                          {edge_id: edge, local_id: local}, 8, limit)
        claim, cost = conflict()
        self.assertEqual((claim.role_index, claim.cell, claim.scene_id), (5, sites[2][0].cell, self.rays[1].scene_parent_id))
        self.assertIsNone(conflict(cost-1)[0])
        self.assertIsNone(conflict(current=fit(other, Span(211., 230.)))[0])
        other.use = Use.PHASE_ANCHOR
        self.assertIsNone(conflict()[0])
        other.use = Use.LOCAL_REFINEMENT
        local.full_direction_interval_degrees = Span(-65., 65.)
        self.assertIsNone(conflict()[0])
        local.full_direction_interval_degrees = Span(-1., 1.)
        raw[peaks[1]] = 15, span
        self.assertIsNone(conflict()[0])
        raw[peaks[1]] = 14, Span(210., 224.)
        self.assertIsNone(conflict()[0])
        raw[peaks[1]] = 14, span
        taper.wall_scenes = ((), (), (replace(sites[2][0], verified=False),), ())
        self.assertIsNone(conflict()[0])
