"""A spare strip is measurable only outside independently occupied user slots."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_guarded_lattice_scene import guarded_bound_role_witnesses
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.native_paired_partition_texture import PairedScanEnd
from x5crop.detection.photo_geometry.native_separated_partition import SeparatedPartitionRead
from x5crop.detection.photo_geometry.native_separated_regions import (
    SeparatedRegionRead, _leading_scenes, _reverse_regions,
)
from x5crop.detection.photo_geometry.native_uniform_scan_end import measure_uniform_end


def ray(i, region, y):
    x = (20, 60, 100)[region]
    return GuardedSceneRay(i, x, ObservationId(f"scene:{i}:{region}:{y}"), Box(x-2, y, x+3, y+5),
                           region, "ff", True)


def group(i, y):
    return tuple((i, r.trace, r.scene_parent_id, r.cell, k)
                 for k in range(3) for r in (ray(i, k, y),))


def read(batch):
    return [GuardedSceneRay(i, x, key, box, k, "ff", True) for i, x, key, box, k in batch]


class SeparatedRegionsTest(unittest.TestCase):
    def setUp(self):
        self.groups = tuple(group(i, y) for i, y in enumerate((70, 220, 370), 1))
        self.chains = _reverse_regions(self.groups, 130., 3, read)
        self.regional = SeparatedRegionRead(("aa",)*9, self.chains)
        self.primary = tuple(ray(i, 1, y) for i, y in enumerate((50, 200, 350), 1))
        self.pixels = np.full((1000, 120, 3), (0, 20, 80), dtype=np.uint16)
        raw = _rgb_bytes(self.pixels[:60, [20, 40, 60, 80, 100]].transpose(1, 0, 2))
        ends = tuple(PairedScanEnd(raw, ObservationId(f"scan:{i}"), ((8, 10),)*5) for i in (0, 1))
        self.texture = SeparatedPartitionRead(ends, "aa", ("aa",)*3, self.primary,
                                             tuple(r.scene_parent_id for r in self.primary), self.regional)
        self.query = NS(trace_positions_px=(20, 60, 100), boundary_axis_scale_px_per_mm=FiniteInterval(18., 20.))

    def measure(self, source, *, texture=None, budget=True, saved=()):
        return measure_uniform_end(source, self.pixels.shape[:2], self.query,
            self.texture if texture is None else texture, FiniteInterval(85., 100.), np.full(3, 62000),
            NS(reserve=lambda *args, **kwargs: budget), 0, saved)

    def test_every_sequence_is_complete_and_each_parent_is_distinct(self):
        self.assertEqual(len(self.chains), 3)
        self.assertFalse(_reverse_regions(self.groups, 145., 3, read))
        self.assertFalse(_reverse_regions((*self.groups[:2], self.groups[-1][:2]), 130., 3, read))
        self.assertFalse(_reverse_regions(self.groups, 130., 3, lambda _: None))
        self.assertFalse(_reverse_regions(self.groups, 130., 3, lambda _: []))
        with self.assertRaises(ValueError):
            replace(self.regional, chains=self.chains[:-1])
        with self.assertRaises(ValueError):
            replace(self.texture, regional=replace(self.regional, chains=tuple(
                (replace(c[0], scene_parent_id=self.primary[0].scene_parent_id), *c[1:])
                if i == 1 else c for i, c in enumerate(self.chains))))
        with self.assertRaises(ValueError):
            replace(self.texture, chain=())

    def test_each_leading_cell_requires_a_complete_projected_suffix(self):
        extra = tuple(group(i, y) for i, y in enumerate((85, 235, 385), 1))
        def probe(groups):
            return _leading_scenes(groups, self.chains, 3, read, 110., 120, .07, 3)
        leading = probe(extra)
        self.assertEqual([r.ordinal for r in leading], [1, 1, 1, 2, 3])
        self.assertFalse(probe(self.groups))
        self.assertFalse(probe((extra[0][1:], *extra[1:])))
        self.assertFalse(probe((group(1, 116), *extra[1:])))
        good = replace(self.regional, original_cells=("aa",)*14, leading=leading)
        with self.assertRaises(ValueError):
            replace(good, leading=leading[:-1])
        with self.assertRaises(ValueError):
            replace(good, chains=())
        with self.assertRaises(ValueError):
            replace(good, leading=(*leading[:-1], self.chains[1][-1]))

    def test_only_full_clipped_field_with_exact_profile_overlap_and_all_slots(self):
        field, = self.measure(self.pixels)
        self.assertTrue(field.high)
        self.assertGreater(field.box.top, 475)
        self.assertEqual(self.measure(None, saved=(field,)), (field,))
        self.assertFalse(self.measure(None, saved=(replace(field, rgb=(0, 5, 7)),)))
        self.assertFalse(self.measure(self.pixels, budget=False))
        empty = replace(self.texture, regional=SeparatedRegionRead(()))
        self.assertFalse(self.measure(self.pixels, texture=empty))
        with self.assertRaises(ValueError):
            replace(empty, uniform_ends=(field,))
        changed = self.pixels.copy()
        changed[field.box.top, field.box.right-1, 1] += 1
        self.assertFalse(self.measure(changed))
        profile = self.texture.ends[1]
        raw = bytearray.fromhex(profile.original_profiles)
        raw[-1] ^= 1
        ends = (self.texture.ends[0], replace(profile, original_profiles=raw.hex()))
        self.assertFalse(self.measure(self.pixels, texture=replace(self.texture, ends=ends)))
        with self.assertRaises(ValueError):
            replace(field, rgb=(1, 20, 80))
        with self.assertRaises(ValueError):
            replace(self.texture, uniform_ends=(replace(field, high=False),))

    def test_outward_binding_needs_all_regions_and_too_little_room_for_a_full_frame(self):
        span, angle = FiniteInterval(302., 308.), FiniteInterval(-1., 1.)
        traces = (20, 60, 100)
        ids = tuple(ObservationId(f"peak:{i}") for i in traces)
        line = NS(vertices=((302., -.01), (308., .01)))
        edge = NS(observation_id=ObservationId("edge:far"), transition_ids=ids, trace_coordinates_px=traces,
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE, full_position_interval_px=span,
            position_protection_interval_px=None, reference_trace_px=59.5, physical_line_region=line,
            full_direction_interval_degrees=angle)
        binding = NS(observation_id=edge.observation_id, full_position_interval_px=span,
            line_evidence=NS(observation_id=edge.observation_id, reference_trace_px=59.5,
                sequence_connection_constraint=None, physical_position_offset_px=FiniteInterval.exact(0.),
                physical_line_region=line, fit_direction_interval_degrees=angle))
        fit = NS(template=NS(frame_width_px=FiniteInterval(100., 120.)), adjacency_relations=(),
                 role_bindings=(None,)*5+(binding,), model_full_role_intervals_px=(span,)*6)
        part = NS(source_normal_extent_px=FiniteInterval(280., 999.))
        roles = NS(compartments=(None, None, part), direction=1,
            positions_by_transition=dict(zip(ids, ((t, span) for t in traces), strict=True)))
        owner = NS(ordinal_roles=roles, separated_scenes=self.texture, source_shape=(1000, 120))
        def test(cells):
            return guarded_bound_role_witnesses(owner, 5, (fit,), edge, cells, 4)
        selected = tuple(c[-1] for c in self.chains)
        self.assertEqual(len(test(selected)), 3)
        self.assertFalse(test(selected[:-1]))
        fit.adjacency_relations = ('contact',)
        self.assertFalse(test(selected))
        fit.adjacency_relations = ()
        part.source_normal_extent_px = FiniteInterval(200., 999.)
        self.assertFalse(test(selected))
        part.source_normal_extent_px = FiniteInterval(280., 999.)
        owner.separated_scenes = replace(self.texture, regional=None)
        self.assertFalse(test(selected))
