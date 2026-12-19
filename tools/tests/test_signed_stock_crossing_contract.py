"""Keep one-sided hypotheses unless all three original material crossings are independently reproduced."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_material_compartments import NativeMaterialCompartment
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.native_paired_roles import interior_width_conflict
from x5crop.detection.photo_geometry.native_raster_divider_contact import RasterDividerContact
from x5crop.detection.photo_geometry.native_raster_stock_flanks import measure_stock_flanks
from x5crop.detection.photo_geometry.native_signed_stock_crossing import (
    RegisteredWallCrossing, SignedStockCrossing, _registered_crossing,
)
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse
from tools.tests.template_test_support import phase_edge


class SignedStockTest(unittest.TestCase):
    def setUp(self):
        self.traces = (10, 20, 30)
        self.pixels = np.full((430, 41, 3), 4000, dtype=np.uint16)
        self.pixels[100:170] = self.pixels[250:320] = 0
        self.walls = ((130, 150), (270, 290))
        self.contacts = tuple(RasterDividerContact(w, False, (64000,)*3, ((0, 4, 1),)*20)
                              for w in self.walls)
        self.blocks = tuple(_rgb_bytes(self.pixels[a:b]) for a, b in self.walls)
        self.rays = tuple(GuardedSceneRay(i, t, ObservationId(f"scene:{i}:{t}"), Box(t, x, t+2, x+6), r,
                          _rgb_bytes(self.pixels[x:x+6, t]), True)
                          for i, x in enumerate((60, 200, 345), 1) for r, t in enumerate(self.traces))
        self.parts = tuple(NativeMaterialCompartment(i, s, tuple((t, s) for t in self.traces), ())
            for i, s in enumerate((FiniteInterval(0., 129.5), FiniteInterval(149.5, 269.5),
                                   FiniteInterval(289.5, 429.5)), 1))

    def read(self, *, replay=None, visits=10**8):
        work = NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                      persistent_input_bytes=0, maximum_temporary_bytes=10**8)
        planes = np.asarray(paired_stock_color_planes(np.zeros((1, 3), dtype=int)))
        return measure_stock_flanks(None if replay is not None else self.pixels, self.pixels.shape[:2],
            self.contacts, self.walls, self.blocks, self.rays, self.traces, (10, 16, 2), (planes,)*3,
            np.full(3, 257), np.full(3, 63000), work, replay=replay)

    def test_signed_dark_path_and_bright_link_replay(self):
        reads = self.read()
        self.assertEqual(len(reads), 2)
        self.assertTrue(all(ray.stock_px.width == 10 for wall in reads for ray in wall.rays))
        self.assertEqual(self.read(replay=reads), reads)
        self.assertFalse(self.read(visits=1))
        with self.assertRaises(ValueError):
            self.read(replay=reads[:-1])
        bad = replace(reads[0].rays[0], original_rgb_hex="ffff"*3 + reads[0].rays[0].original_rgb_hex[12:])
        with self.assertRaisesRegex(ValueError, "original divider"):
            self.read(replay=(replace(reads[0], rays=(bad, *reads[0].rays[1:])), reads[1]))
        self.pixels[190, 10] = 0
        self.assertIsNone(self.read()[0].rays[0].stock_px)
        self.pixels[190, 10] = 4000
        self.pixels[155, 10] = 4000
        self.assertIsNone(self.read()[0].rays[0].stock_px)
        self.contacts = (replace(self.contacts[0], depths=((1, 4, 1),)*20), self.contacts[1])
        self.assertEqual(len(self.read()), 1)

    def test_interleaved_width_checks_all_rays_models_and_the_original_entry(self):
        ids = tuple(ObservationId(f"peak:{t}") for t in self.traces)
        angle = FiniteInterval(-1., 1.)
        width = PositiveInterval(110., 120.)
        for index, x, far in ((1, 115., 5.), (3, 210., 100.)):
            region = PhysicalLineRegion(20., ((x, 0.),))
            edge = replace(phase_edge("edge", x), reference_trace_px=20., transition_ids=ids,
                trace_coordinates_px=self.traces, physical_line_region=region, canonical_direction_degrees=0.,
                fit_direction_interval_degrees=angle, full_direction_interval_degrees=angle)
            peaks = tuple((key, t, FiniteInterval(x-.5, x+.5)) for key, t in zip(ids, self.traces, strict=True))
            line = Record(observation_id=edge.observation_id, reference_trace_px=20., physical_line_region=region,
                sequence_connection_constraint=None, physical_position_offset_px=FiniteInterval.exact(0.),
                fit_direction_interval_degrees=angle)
            bindings = [None]*6
            bindings[index] = Record(observation_id=edge.observation_id, use=SequenceBindingUse.PHASE_ANCHOR,
                line_evidence=line, full_position_interval_px=edge.full_position_interval_px)
            wall = Record(barrier=FiniteInterval(20., 30.)) if index == 1 else None

            def check(*, base=wall, budget=100000, opposite=far, rays=self.rays, raw=peaks):
                roles = NativeOrdinalRoleEvidence(1, self.parts, (), (), raw,
                    allow_scene_role_refutation=False, original_scene_rays=rays)
                order = Record(confirmed=rays, strip_chain_sites=((0, 3, 6), (1, 4, 7)),
                               strip_chains=tuple(tuple(rays[i].scene_parent_id for i in row)
                                                  for row in ((0, 3, 6), (1, 4, 7))))
                model = [FiniteInterval(0., 400.)]*6
                model[index] = edge.full_position_interval_px
                model[index ^ 1] = FiniteInterval.exact(opposite)
                fit = Record(template=Record(count=3, direction=1, frame_width_px=width),
                    pitch_fit=Record(frame_width_px=width), role_bindings=tuple(bindings),
                    model_full_role_intervals_px=tuple(model), adjacency_relations=())
                return interior_width_conflict(roles, (fit,), edge, index, guard=5, work_limit=budget,
                    raster_height=41, strip_order=order, entry=base)

            conflict, spent = check()
            self.assertEqual(conflict.crossing.traces, self.traces)
            self.assertIsNone(check(budget=spent-1)[0])
            self.assertIsNone(check(opposite=155.)[0])
            self.assertIsNone(check(rays=self.rays[:-1])[0])
            self.assertIsNone(check(raw=peaks[:-1])[0])
            if index == 1:
                self.assertIsNone(check(base=None)[0])
                self.assertIsNone(check(base=Record(barrier=FiniteInterval(8., 18.)))[0])
                self.assertEqual(self.parts[0].source_normal_extent_px.minimum, 0.)

    def test_signed_conflict_requires_the_same_line_full_width_and_six_scene_identities(self):
        reads = self.read()
        peaks = tuple(ObservationId(f"peak:{t}") for t in self.traces[1:])
        for direction in (1, -1):
            for high, x in ((True, 250.), (False, 169.)):
                idx = 2 + int(high == (direction > 0))
                region = PhysicalLineRegion(20., ((x, 0.),))
                angle = FiniteInterval(-1., 1.)
                edge = replace(phase_edge("edge", x), reference_trace_px=20., transition_ids=peaks,
                    trace_coordinates_px=self.traces[1:], physical_line_region=region, canonical_direction_degrees=0.,
                    fit_direction_interval_degrees=angle, full_direction_interval_degrees=angle)
                positions = tuple((key, t, FiniteInterval(x-.1, x+.1))
                                  for key, t in zip(peaks, self.traces[1:], strict=True))
                roles = NativeOrdinalRoleEvidence(direction, self.parts, (), (), positions,
                    allow_scene_role_refutation=False, original_scene_rays=self.rays,
                    paired_scene_parents=tuple(r.scene_parent_id for r in self.rays))
                line = Record(observation_id=edge.observation_id, reference_trace_px=20., physical_line_region=region,
                    sequence_connection_constraint=None, physical_position_offset_px=FiniteInterval.exact(0.),
                    fit_direction_interval_degrees=angle)
                bindings = [None]*6
                bindings[idx] = Record(observation_id=edge.observation_id, use=SequenceBindingUse.PHASE_ANCHOR,
                    line_evidence=line, full_position_interval_px=edge.full_position_interval_px)
                width = PositiveInterval(110., 120.)
                model = [FiniteInterval(50., 390.)]*6
                model[idx] = edge.full_position_interval_px
                fit = Record(template=Record(count=3, direction=direction, frame_width_px=width),
                    pitch_fit=Record(frame_width_px=width), role_bindings=tuple(bindings),
                    model_full_role_intervals_px=tuple(model), adjacency_relations=())

                def check(*, original=roles, bound=100000, bands=reads, candidate=edge):
                    return interior_width_conflict(original, (fit,), candidate, idx, guard=5,
                        work_limit=bound, raster_height=41, stock_flanks=bands)

                conflict, spent = check()
                self.assertIsInstance(conflict.crossing, SignedStockCrossing)
                self.assertIsNone(check(bound=spent-1)[0])
                self.assertIsNone(check(bands=())[0])
                self.assertIsNone(check(original=replace(roles, original_scene_rays=self.rays[:3]+self.rays[4:]))[0])
                self.assertIsNone(check(original=replace(roles, raw_position_records=positions[:1]))[0])
                enlarged = replace(edge, full_position_interval_px=FiniteInterval(x-30, x+30))
                self.assertIsNone(check(candidate=enlarged)[0])
                fit.pitch_fit.frame_width_px = PositiveInterval(95., 120.)
                self.assertIsNone(check()[0])
                fit.pitch_fit.frame_width_px = width
                crossing = PositiveInterval(130., 140.)
                fit.pitch_fit.frame_width_px = fit.template.frame_width_px = crossing
                partial = tuple(replace(band, rays=(replace(band.rays[0], stock_px=None), *band.rays[1:]))
                                for band in reads)
                wall, charge = check(bands=partial)
                self.assertIsInstance(wall.crossing, RegisteredWallCrossing)
                self.assertIsNone(check(bands=partial, bound=charge-1)[0])
                self.assertIsNone(check(bands=partial, candidate=enlarged)[0])
                self.assertIsNone(check(bands=partial, original=replace(roles, original_scene_rays=self.rays[1:-1]))[0])
                fit.pitch_fit.frame_width_px = fit.template.frame_width_px = width
                line.physical_position_offset_px = FiniteInterval.exact(.1)
                self.assertIsNone(check()[0])

    def test_original_wall_requires_both_all_independent_boxes_and_all_three_joint_sites(self):
        roles = Record(compartments=self.parts, original_scene_rays=self.rays)
        for high, position, shift, contact in ((True, 250., -130., self.walls[0]),
                                                (False, 169., 130., self.walls[1])):
            box = FiniteInterval(position-1., position+1.)
            readings = tuple((t, box) for t in self.traces[:2])

            def check(samples=readings, original=roles, band=contact, anchor=box, slope=.02):
                return _registered_crossing(original, self.parts[1], high, 5, band, samples,
                                            20., anchor, slope, shift, shift)

            proof = check()
            self.assertIsInstance(proof, RegisteredWallCrossing)
            self.assertEqual(proof.traces, self.traces)
            self.assertTrue(proof.beyond(high, 5))
            self.assertIsNone(check(band=(contact[0]-1, contact[1])))
            self.assertIsNone(check(original=Record(compartments=self.parts, original_scene_rays=self.rays[1:-1])))
            expanded = FiniteInterval(position-20., position+20.)
            self.assertIsNone(check(anchor=expanded))
            self.assertIsNone(check(samples=((10, expanded), (20, box))))
            # Each independent origin crosses at its own trace, but a large
            # extrapolation to the third scene leaves a feasible position.
            self.assertIsNone(check(slope=.5))
            self.assertIsNone(check(samples=((10, box), (20, FiniteInterval.exact(position+2.)))))

    def test_touching_the_guard_is_not_a_conflict(self):
        through = (FiniteInterval(120., 144.99999999),)*3
        pairs = tuple((a.scene_parent_id, b.scene_parent_id)
                      for a, b in zip(self.rays[:3], self.rays[3:6], strict=True))
        claim = SignedStockCrossing((130, 150), self.traces, pairs, (FiniteInterval(150., 160.),)*3, through, .02)
        self.assertFalse(claim.beyond(True, 5))
        self.assertTrue(replace(claim, opposite_px=(FiniteInterval(120., 144.99),)*3).beyond(True, 5))
