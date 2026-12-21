"""The whole-strip curve locates reads. Only other gaps may supply a wall's material."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState, BoundaryRole
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_neighboring_stock import _cell_extremes, _two_chains
from x5crop.detection.photo_geometry.native_profile_front import profile_fronts
from x5crop.detection.photo_geometry.native_profile_stock import (
    ProfileSeed, ProfileStockRead, _observed_walls, _paired_seed, _profile_bands,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis


def budget(visits=10**8):
    return NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                   persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class ProfileStockTest(unittest.TestCase):
    def setUp(self):
        self.template = Row(count=4, frame_width_px=Span(80., 100.), pitch_px=Span(100., 140.))
        self.seed = ProfileSeed(Id("end"), (Id("start"),), (Id("rise"),), 224, 236)
        self.bands = ((100, 120), (220, 240), (340, 360))
        self.curves = np.full((4, 480, 3), 25000, dtype=np.uint32)
        for a, b in self.bands:
            self.curves[:, a:b] = (3000, 3000, 12000)

    def plan(self):
        return _profile_bands(self.curves, self.seed, self.template, 480, 4, 1)

    def test_three_level_identity_rejects_merges_extra_bands_missing_flanks_and_count_changes(self):
        self.assertEqual(self.plan(), self.bands)
        self.curves[:, 109:111] = 11700
        self.assertFalse(self.plan())
        self.curves[:, 109:111] = 6000
        self.curves[:, 275:290] = 6000
        self.assertFalse(self.plan())
        self.curves[:, 275:290] = 25000
        self.curves[0, 100:120] = 65000
        self.assertFalse(self.plan())
        self.curves[0, 100:120] = 6000
        self.curves[:, 120:170] = 6000
        self.assertFalse(self.plan())
        self.curves[:, 120:170] = 25000
        self.template.count = 5
        self.assertFalse(self.plan())
        self.template.count = 4
        self.template.pitch_px = Span(121., 140.)
        self.assertFalse(self.plan())

    def test_all_same_query_rises_constrain_the_only_read(self):
        query = Row(query_id="q", lane_id="lane", boundary_axis="x", trace_positions_px=(5, 50, 95),
                    trace_axis_scale_px_per_mm=1., boundary_axis_scale_px_per_mm=1.)
        def point(x, t, sign):
            return Row(query_id="q", trace_coordinate_px=t, transition_id=Id(f"p:{x}:{t}"), polarity=sign,
                       left_tone_mean=300-sign, right_tone_mean=300+sign,
                       physical_position_interval_px=Span(x-.5, x+.5))
        raw = {}
        def edge(x, role, sign):
            peaks = tuple(point(x, t, sign) for t in (5, 95))
            raw.update((p.transition_id, p) for p in peaks)
            return Row(observation_id=Id(role.value), transition_ids=tuple(p.transition_id for p in peaks),
                       trace_coordinates_px=(5, 95), polarity=sign, measurement_basis=Basis.DIRECT_TRACE,
                       sequence_connection_constraint=None, aggregate_support_id=None, raw_evidence_group_id=None,
                       physical_line_region=PhysicalLineRegion(50., ((float(x), 0.),)), qualified_anchor_roles=(role,),
                       evidence_state=BoundaryEvidenceState.SUPPORT, canonical_position_px=x)
        left = edge(220, BoundaryRole.END, -1)
        right = edge(240, BoundaryRole.START, 1)
        group = Row(query=query, coverage=Row(complete=True), transitions=tuple(raw.values()))
        def read(visits=10**8):
            return _paired_seed((480, 101), query, self.template, (left, right), {"end": left, "start": right},
                                raw, (group,), 4, 1, budget(visits))
        self.assertEqual((read().first, read().past), (222, 239))
        self.assertIsNone(read(1))
        group.transitions += (point(223, 5, 1),)
        self.assertIsNone(read())
        group.transitions = group.transitions[:-1]
        group.transitions[-1].query_id = "other"
        self.assertIsNone(read())

    def test_leave_one_out_wall_and_replay(self):
        x, y = np.indices((480, 180))
        source = ((3*y+5*x) % 201).astype(np.uint16)[:, :, None]+np.asarray((50300, 49300, 48300), dtype=np.uint16)
        source[:, 42:130] = (14000, 12000, 10000)
        query = Row(trace_positions_px=(50, 80, 100, 125))
        profile = np.full((4, 240, 3), (28000, 24000, 20000), dtype=np.uint32)
        def read(work, replay=None):
            return _observed_walls(source if replay is None else None, source.shape[:2], query,
                                   self.bands, (4, 8, 2), profile, work, replay, None)
        paid = budget()
        result = read(paid)
        self.assertIsNotNone(result)
        self.assertEqual(len(result[1]), 3)
        again = budget()
        self.assertEqual(read(again, Row(divider_rgb_hex=result[2]))[2], result[2])
        self.assertEqual(again.steps, paid.steps)
        self.assertIsNone(read(budget(sum(s.value_visit_bound for s in paid.steps)-1)))
        profile[1, 54, 1] += 1
        with self.assertRaises(ValueError):
            read(budget(), Row(divider_rgb_hex=result[2]))
        profile[1, 54, 1] -= 1
        # Its own pixels fit the joint hull. Neither of the other two
        # samples contains this color, so it cannot validate its own wall.
        source[104:116, 42:130] = (18000, 15500, 12500)
        profile[:, 52:58] = (36000, 31000, 25000)
        self.assertIsNone(read(budget()))

    def test_reverse_paths_keep_original_order_and_never_share_parents(self):
        def ray(i, j):
            t = 30+10*j
            x = i*120+2*j
            return GuardedSceneRay(i, t, Id(f"site:{i}:{j}"), Box(t-1, x, t+2, x+3), 1, "0000"*9, True)
        rays = tuple(ray(i, j) for i in range(1, 5) for j in range(4))
        def pair(rows, reverse):
            return _two_chains(rows, 4, self.template.frame_width_px, 100, 1, reverse=reverse)
        first = pair(rays, False)
        second = pair(tuple(r for r in rays if all(r not in row for row in first)), True)
        self.assertEqual(tuple(r.ordinal for r in second[0]), (1, 2, 3, 4))
        self.assertEqual(second[0][0], ray(1, 3))
        anchors = tuple(Row(support=Span(a+1., b-1.), sides=(1, 2)) for a, b in self.bands)
        proof = ProfileStockRead(self.seed, "", self.bands, ("0000",)*16, first, second, anchors, ((),)*4)
        with self.assertRaises(ValueError):
            replace(proof, reverse_chains=first)
        with self.assertRaises(ValueError):
            replace(proof, reverse_chains=())
        batch = [(r.ordinal, r.trace, "shared", r.cell, 1) for r in rays]
        self.assertEqual(_cell_extremes(batch, by_trace=False), [row for row in batch if row[1] in (30, 60)])
        self.assertEqual(_cell_extremes(batch, by_trace=True), batch)

    def test_front_stops_at_first_stock_pixel_and_replays_the_whole_read(self):
        source = np.random.default_rng(42).integers(15000, 45000, (110, 21, 3), dtype=np.uint16)
        source[23, 10] = 0
        source[82, 10] = 0
        lower = np.full(6, 53000)
        upper = np.full(6, 65000)
        rails = (lower, upper, lower[:3], lower[:3])
        planes = (np.column_stack((np.eye(3), np.full(3, -1000.))),)*3
        def site(i, x):
            return GuardedSceneRay(i, 10, Id(f"p:{i}"), Box(0, x, 21, x+21), 0,
                                   _rgb_bytes(source[x:x+21, 10]), True)
        left, right = site(1, 55), site(2, 31)
        batch = [(r.ordinal, r.trace, r.scene_parent_id, r.cell, r.region) for r in (left, right)]
        samples = tuple(_rgb_bytes(source[b.top:b.bottom]) for _, _, _, b, _ in batch)
        def read(work, replay=None):
            return profile_fronts(source if replay is None else None, ((left,), (right,), (), ()), batch,
                                  samples, planes, np.full(3, 1000), rails, (22, 44, 5), work, 0, replay)
        work = budget()
        rows = read(work)
        self.assertEqual(rows[0][0].tip, Box(0, 77, 21, 82))
        self.assertEqual(rows[1][0].tip, Box(0, 24, 21, 29))
        self.assertEqual(read(budget(), Row(fronts=rows)), rows)
        self.assertIsNone(read(budget(sum(s.value_visit_bound for s in work.steps)-1)))
        with self.assertRaises(ValueError):
            read(budget(), Row(fronts=rows[1:]))
        with self.assertRaises(ValueError):
            replace(rows[0][0], tip=rows[1][0].tip)
        source[77, 0] = 0
        source[24:31] = 22000
        broken = read(budget())
        self.assertIsNone(broken[0][0].tip)
        self.assertIsNone(broken[1][0].tip)
        self.assertEqual(broken[1][0].origin, right)
